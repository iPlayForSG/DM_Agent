"""下一代单环 D&D 5e 2024 地下城主引擎（DMEngine）。

5 节点单图架构：
prepare_turn -> dm_step -> execute_tool -> check_mechanics -> commit_turn
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import sqlite3
import time
from typing import Annotated, Any, Dict, List, Optional, Sequence, TypedDict
from uuid import uuid4

import model_backends  # noqa: F401
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.errors import GraphInterrupt
from langgraph.types import Command, interrupt
from pydantic import ValidationError

from agent_tools import AgentToolExecution, AgentToolService, merge_patch, reconcile_state_delta
from chronicle import compile_campaign_chronicle, compute_anchored_history_start, format_recalled_chapter_archives
from combat_flow import after_tool as update_combat_flow, guidance as combat_guidance, handoff_ready, initial_flow, narrative_scope
from context_compact import (
    CompactionQueue,
    apply_compaction_candidate,
    effective_context_tokens,
    generate_compaction_candidate,
    render_anchored_recent_history,
    resolve_context_window_policy,
)
from d20_bonuses import decision_context, graph_decision, replay_pending_rolls
from dm_tools import BATCH_SAFE_TOOLS, PRE_CHECK_PREP_TOOLS, SIMULTANEOUS_CHECK_TOOLS, TOOL_SPECS, ToolCatalog
from game_logic import GameLogic
from model_backends import (
    ANTIGRAVITY_CLI_PROVIDER,
    CODEX_CLI_PROVIDER,
    CodingAgentCLIChatModel,
    DEFAULT_MODEL_PROVIDER,
    INVALID_TOOL_ARGS_KEY,
    OPENAI_COMPATIBLE_PROVIDER,
    REASONING_EFFORT_PROVIDERS,
    default_cli_command,
    default_model_name,
    default_reasoning_effort,
)
from models import (
    AdventureHook,
    ChatMessage,
    GameState,
    NodeTrace,
    PendingTurnState,
    RollRecord,
    SessionEvent,
    TokenUsageSummary,
    ToolResult,
    TurnResult,
    TurnTrace,
)
from inventory_narration import ensure_inventory_annotations, inventory_annotations
from prompts import build_dm_instruction, build_dm_turn_tail
from roll_capture import capture_rolls, settle_rolls, tool_roll_context
from storage import GAME_DIR
from token_usage import TokenUsageCapture, capture_token_usage, merge_token_usage, record_model_usage
from turn_stream import emit_turn_stream_event, remaining_turn_seconds
from world_prep import WorldPrepQueue, apply_world_prep
from world_state import WORLD_TOOLS, agenda_context

try:
    from langchain_openai import ChatOpenAI
except Exception:  # pragma: no cover - optional in offline unit tests
    ChatOpenAI = None

try:
    from langgraph.checkpoint.sqlite import SqliteSaver
except Exception:  # pragma: no cover
    SqliteSaver = None


PROMPT_CONTEXT_MAX_CHARS = 7200
CHRONICLE_CONTEXT_MAX_CHARS = 5600
WORLD_CONTEXT_MAX_CHARS = 4200
STATE_SUMMARY_MAX_CHARS = 7200
MAX_TOOL_STEPS = 18
MAX_SAFE_BATCH_SIZE = 6
MAX_SIMULTANEOUS_CHECKS = 3
CANCEL_INPUTS = {"取消", "算了", "暂不决定", "cancel"}
TRANSIENT_ERRORS = (
    "timeout",
    "timed out",
    "rate limit",
    "429",
    "502",
    "503",
    "504",
    "connection",
    "temporary",
    "temporarily unavailable",
    "returned invalid json",
    "returned an empty response",
    "contained no completed agent message",
    "ended before turn.completed",
)


class DMTurnState(TypedDict, total=False):
    mode: str
    thread_id: str
    user_input: str
    initial_game_state: Dict[str, Any]
    game_state: Dict[str, Any]
    messages: Annotated[List[BaseMessage], add_messages]
    phase: str
    instruction: str
    session_context: Dict[str, Any]
    allowed_tools: List[str]
    combat_flow: Dict[str, Any]
    rag_context: str
    rag_metadata: Dict[str, Any]
    tool_results: List[Dict[str, Any]]
    timeline_events: List[Dict[str, Any]]
    state_delta: Dict[str, Any]
    node_traces: List[Dict[str, Any]]
    step_count: int
    consecutive_tool_errors: int
    enemy_turn_nudges: int
    narration_cap_nudge_sent: bool
    world_prep_plan_id: str
    world_prep_token_usage: Dict[str, Any]
    compaction_task_id: str
    compaction_token_usage: Dict[str, Any]
    turn_status: str
    final_response: str
    narrative_mode: str
    rule_conflict_message: str
    pending_dice_replay: List[Dict[str, Any]]


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "".join(parts)
    return str(content or "")


def _is_transient_error(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".casefold()
    return any(marker in text for marker in TRANSIENT_ERRORS)


def _checkpoint_db_default() -> str:
    return os.path.join(GAME_DIR, "langgraph_checkpoints.sqlite")


class DMEngine:
    """单环 D&D 5e 2024 DM 引擎：无二次改写器、无关键词意图猜测、严格工具结算与原子提交。"""

    def __init__(
        self,
        rag_engine: Any = None,
        tool_service: Optional[AgentToolService] = None,
        *,
        model_name: str = "",
        reasoning_effort: str = "",
        api_key: str = "",
        base_url: str = "",
        model_provider: str = DEFAULT_MODEL_PROVIDER,
        cli_command: str = "",
        cli_timeout_s: int = 300,
        enable_model: bool = False,
        checkpoint_mode: Optional[str] = None,
        checkpoint_db_path: Optional[str] = None,
        world_prep: Optional[WorldPrepQueue] = None,
    ):
        self.rag_engine = rag_engine
        self.tool_service = tool_service or AgentToolService(rag_engine, None, None)
        self.model_provider = str(model_provider or DEFAULT_MODEL_PROVIDER).strip().lower()
        self.model_name = str(model_name or "").strip() or default_model_name(self.model_provider)
        self.reasoning_effort = str(reasoning_effort or "").strip() or default_reasoning_effort(self.model_provider)
        self.api_key = str(api_key or "")
        self.base_url = str(base_url or "")
        self.cli_command = str(cli_command or "").strip() or default_cli_command(self.model_provider)
        self.cli_timeout_s = max(10, min(int(cli_timeout_s or 300), 1800))
        self.enable_model = bool(enable_model)
        self.world_prep: Optional[WorldPrepQueue] = world_prep
        self.compaction_queue: CompactionQueue = CompactionQueue()
        self._model: Any = None
        self._sqlite_conn: Optional[sqlite3.Connection] = None
        self.checkpoint_backend = "memory"
        self.checkpoint_db_path = ""
        self.checkpoint_warning = ""
        self._checkpointer = self._init_checkpointer(checkpoint_mode, checkpoint_db_path)
        self._graph = self._build_graph()

    @property
    def preparation(self) -> Optional[WorldPrepQueue]:
        return self.world_prep

    @preparation.setter
    def preparation(self, value: Optional[WorldPrepQueue]) -> None:
        self.world_prep = value

    def _init_checkpointer(self, mode: Optional[str], db_path: Optional[str]) -> Any:
        effective_mode = (mode or os.getenv("LANGGRAPH_CHECKPOINT_MODE", "sqlite")).strip().lower()
        if effective_mode == "memory" or SqliteSaver is None:
            self.checkpoint_backend = "memory"
            if effective_mode != "memory" and SqliteSaver is None:
                self.checkpoint_warning = "langgraph-checkpoint-sqlite unavailable; using in-memory checkpointer."
            return InMemorySaver()
        resolved_path = db_path or os.getenv("LANGGRAPH_CHECKPOINT_DB_PATH") or _checkpoint_db_default()
        try:
            os.makedirs(os.path.dirname(os.path.abspath(resolved_path)), exist_ok=True)
            self._sqlite_conn = sqlite3.connect(resolved_path, check_same_thread=False)
            saver = SqliteSaver(self._sqlite_conn)
            saver.setup()
            self.checkpoint_backend = "sqlite"
            self.checkpoint_db_path = resolved_path
            return saver
        except Exception as exc:  # pragma: no cover
            self.checkpoint_backend = "memory"
            self.checkpoint_warning = f"SQLite checkpointer fallback to memory: {exc}"
            return InMemorySaver()

    def _ensure_checkpointer_ready(self) -> None:
        if self.checkpoint_backend != "sqlite" or SqliteSaver is None:
            return
        conn = self._sqlite_conn
        if conn is not None:
            try:
                conn.execute("SELECT 1")
                return
            except sqlite3.ProgrammingError:
                self._sqlite_conn = None
        self._checkpointer = self._init_checkpointer("sqlite", self.checkpoint_db_path or None)
        self._graph = self._build_graph()

    def _delete_checkpoint_thread(self, thread_id: str, *, turn_number: int = 0) -> None:
        if not thread_id:
            return
        deleter = getattr(self._checkpointer, "delete_thread", None)
        if callable(deleter):
            try:
                deleter(thread_id)
            except Exception:
                pass
        if self._sqlite_conn is not None and turn_number > 0 and turn_number % 20 == 0:
            try:
                self._sqlite_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass

    def close(self) -> None:
        if self.world_prep is not None:
            self.world_prep.close()
        if self.compaction_queue is not None:
            self.compaction_queue.close()
        try:
            from codex_transport import close_codex_sessions
            close_codex_sessions()
        except Exception:
            pass
        try:
            from antigravity_transport import close_antigravity_sessions
            close_antigravity_sessions()
        except Exception:
            pass
        if self._sqlite_conn is not None:
            try:
                self._sqlite_conn.close()
            except Exception:
                pass
            self._sqlite_conn = None

    def registered_agent_topology(self) -> Dict[str, List[str]]:
        return ToolCatalog.topology()

    def _create_model(self) -> Any:
        if self._model is not None:
            return self._model
        if not self.enable_model:
            raise RuntimeError("模型尚未配置，请在设置中完成模型档案配置后再开始跑团。")
        if self.model_provider == OPENAI_COMPATIBLE_PROVIDER:
            if ChatOpenAI is None:
                raise RuntimeError("langchain-openai 未安装，无法连接 OpenAI 兼容模型。")
            return ChatOpenAI(
                model=self.model_name,
                api_key=self.api_key,
                base_url=self.base_url or None,
                timeout=self.cli_timeout_s,
                max_retries=0,
                stream_usage=True,
            )
        return CodingAgentCLIChatModel(
            provider=self.model_provider,
            command=self.cli_command,
            model_name=self.model_name,
            reasoning_effort=self.reasoning_effort if self.model_provider in REASONING_EFFORT_PROVIDERS else "",
            timeout_s=self.cli_timeout_s,
        )

    def _create_background_prep_model(self) -> Any:
        """后台 WorldPrep 仅需生成轻量 JSON 设定草稿，在支持推理强度的 CLI 上自动使用 low 档位以避免长耗时思考抢占前台资源。"""
        if self._model is not None or not self.enable_model:
            return self._create_model()
        if self.model_provider in REASONING_EFFORT_PROVIDERS:
            return CodingAgentCLIChatModel(
                provider=self.model_provider,
                command=self.cli_command,
                model_name=self.model_name,
                reasoning_effort="low",
                timeout_s=min(self.cli_timeout_s, 120),
            )
        return self._create_model()

    def compact_state_now(
        self,
        state: GameState,
        *,
        force_chapter: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """立即对当前存档执行一次章内滚动整编（或大章封存归档），同步合并 Token 统计并清理旧后台队列。"""
        bg_model = (
            self._create_background_prep_model()
            if (self._model is not None or self.enable_model)
            else None
        )
        if self.compaction_queue is not None:
            self.compaction_queue.clear(state.game_id)
        candidate = generate_compaction_candidate(
            state,
            model=bg_model,
            force_rolling=True,
            force_chapter=force_chapter,
            provider=self.model_provider,
            model_name=self.model_name,
        )
        if candidate is None:
            return None
        applied = apply_compaction_candidate(state, candidate)
        if applied is None:
            return None
        policy = resolve_context_window_policy(self.model_provider, self.model_name)
        state.campaign.compaction.context_window_tokens = policy.context_window_tokens
        state.campaign.compaction.auto_compact_token_limit = policy.auto_compact_token_limit
        raw_usage = applied.get("token_usage")
        if isinstance(raw_usage, dict) and raw_usage:
            delta_usage = TokenUsageSummary.model_validate(raw_usage)
            if delta_usage.llm_calls > 0:
                state.token_usage = merge_token_usage(state.token_usage, delta_usage)
        return applied

    @staticmethod
    def _state_fingerprint(state: GameState) -> str:
        raw = state.model_dump(mode="json")
        for key in (
            "state_version",
            "updated_at",
            "pending_turn",
            "chat_history",
            "turn_traces",
            "token_usage",
            "last_turn_token_usage",
        ):
            raw.pop(key, None)
        encoded = json.dumps(raw, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _strip_inline_action_options(response: str) -> str:
        lines = str(response or "").splitlines()
        if not lines:
            return ""
        # Remove trailing numbered/bulleted suggested player action lists
        item_pat = re.compile(r"^\s*(?:[1-9][\.、\)）]|[A-Da-d][\.、\)）]|[-*•])\s+\S+")
        header_pat = re.compile(r"^\s*(?:你可以|你可以选择|接下来你可以|可选行动|行动建议|选项)[：:]?\s*$")
        end = len(lines)
        while end > 0 and not lines[end - 1].strip():
            end -= 1
        list_start = end
        count = 0
        while list_start > 0 and item_pat.match(lines[list_start - 1]):
            list_start -= 1
            count += 1
        if count >= 2:
            cut = list_start
            while cut > 0 and not lines[cut - 1].strip():
                cut -= 1
            if cut > 0 and header_pat.match(lines[cut - 1]):
                cut -= 1
            if cut > 0:
                return "\n".join(lines[:cut]).rstrip()
        return str(response or "").strip()

    @classmethod
    def clean_player_response(cls, response: str) -> str:
        text = str(response or "").strip()
        if not text:
            return ""
        if text.startswith("```") and text.endswith("```"):
            lines = text.splitlines()
            if len(lines) >= 2:
                text = "\n".join(lines[1:-1]).strip()
        text = cls._strip_inline_action_options(text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    _CORE_MECHANIC_KEYWORDS: tuple[tuple[str, str], ...] = (
        ("隐匿", "躲藏 Hide 隐形"),
        ("躲藏", "躲藏 Hide 隐形"),
        ("突袭", "突袭 Surprise 先攻"),
        ("擒抱", "擒抱 Grappled 徒手打击"),
        ("推撞", "推撞 Shove 徒手打击"),
        ("借机", "借机攻击 Opportunity Attack"),
        ("包夹", "包夹 夹击 Flanking"),
        ("夹击", "包夹 夹击 Flanking"),
        ("掩护", "掩护 Cover 半身 四分之三"),
        ("仪式", "仪式施法 Ritual"),
        ("力竭", "力竭 Exhaustion"),
        ("死亡豁免", "死亡豁免 Death Saving Throw"),
        ("短休", "短休 Short Rest 生命骰"),
        ("长休", "长休 Long Rest"),
        ("双持", "轻型 Light 双持武器"),
        ("武器精通", "武器精通 Weapon Mastery"),
        ("水下", "水下战斗 Underwater"),
        ("坠落", "坠落伤害 Falling"),
        ("窒息", "窒息 Suffocation"),
        ("追逐", "追逐 Chase"),
        ("英雄激励", "英雄激励 Heroic Inspiration"),
    )

    def _retrieve_rules(
        self,
        user_input: str,
        state: Optional[GameState] = None,
    ) -> tuple[str, Dict[str, Any]]:
        lines: List[str] = []
        queries_used: List[str] = []
        matched_monster_ids: List[str] = []
        matched_spell_names: List[str] = []
        query = str(user_input or "").strip()

        # 1) 零延迟（<1ms 内存索引）自动预取当前场景/本轮焦点中的 MM2025 权威怪物模板（仅扫描玩家输入、上轮场景正文及标题命中当前场景的地点/NPC/线索条目，排除无关阵营背景噪声）
        monster_store = getattr(self.tool_service, "monster_storage", None) if self.tool_service else None
        if state is not None and monster_store is not None and hasattr(monster_store, "match_templates_in_text"):
            scan_chunks: List[str] = []
            if query:
                scan_chunks.append(query)
            visible_msgs = [m for m in (state.chat_history or []) if m.kind != "tool_result"]
            last_scene_text = str(visible_msgs[-1].content or "")[:800] if visible_msgs else ""
            if last_scene_text:
                scan_chunks.append(last_scene_text)
            active_scene_probe = f"{query}\n{last_scene_text}"
            try:
                focus_set = set(state.world.focus_ids(query))
                for eid, entry in (state.world.entries or {}).items():
                    kind = getattr(entry.fact, "kind", "")
                    if kind not in {"location", "npc", "clue"} and eid not in focus_set:
                        continue
                    title_clean = re.sub(r"[“”\"'（）()：:·\s]+", " ", str(entry.fact.title or "")).strip()
                    matched_entry = eid in focus_set
                    if not matched_entry and active_scene_probe and title_clean:
                        # 匹配标题中的 2 字及以上地名/人名片段（例如“码头区烛巷旧仓库”命中“烛巷”或“旧仓库”）
                        for seg in title_clean.split():
                            if len(seg) >= 2 and seg in active_scene_probe:
                                matched_entry = True
                                break
                            for k in range(len(seg) - 1):
                                sub = seg[k : k + 2]
                                if sub not in {"码头", "城区", "旧屋", "酒馆"} and sub in active_scene_probe:
                                    matched_entry = True
                                    break
                            if matched_entry:
                                break
                    if matched_entry:
                        scan_chunks.append(f"{entry.fact.title} {entry.fact.summary} {entry.basis}")
            except Exception:
                pass
            if scan_chunks:
                combined_scan = "\n".join(scan_chunks)
                # 1a) 优先匹配本局/本模组内置的关键人物与专属头目模板（如 mod-npc-renaer-neverember）
                try:
                    from adventure_service import load_adventure_modules
                    from models import MonsterTemplate
                    from scene_actors import creature_type as canonical_creature_type

                    candidate_game_templates = dict(state.monster_templates or {})
                    adv_id = str(getattr(state.campaign, "selected_adventure_id", "") or "").strip()
                    if adv_id:
                        mod_seed = load_adventure_modules().get(adv_id) or {}
                        for raw_t in mod_seed.get("monster_templates") or []:
                            if isinstance(raw_t, dict) and raw_t.get("monster_id") not in candidate_game_templates:
                                tmpl_obj = MonsterTemplate.model_validate(raw_t)
                                candidate_game_templates[tmpl_obj.monster_id] = tmpl_obj

                    for mid, tmpl in candidate_game_templates.items():
                        base_name = re.split(r"[·（(\s]+", tmpl.name.replace("“", "").replace("”", "").strip())[0]
                        alt_base = (
                            base_name.replace("瑞纳尔", "雷纳尔")
                            .replace("瓦罗", "沃洛")
                            .replace("那兹纳尔", "内兹纳")
                            .replace("桑巴莱特", "桑巴拉特")
                        )
                        if (
                            mid in combined_scan
                            or tmpl.name in combined_scan
                            or (len(base_name) >= 2 and base_name in combined_scan)
                            or (len(alt_base) >= 2 and alt_base in combined_scan)
                        ):
                            from actor_gear import format_template_gear_brief

                            matched_monster_ids.append(mid)
                            ctype = canonical_creature_type(tmpl.creature_type) or tmpl.creature_type
                            act_str = "；".join(f"{a.name}({a.description})" for a in tmpl.actions[:3])
                            gear_str = format_template_gear_brief(tmpl)
                            gear_part = f" | 默认装备(可按剧情增删替换): {gear_str}" if gear_str else ""
                            lines.append(
                                f"[模组专属人物/怪物模板] {tmpl.name} (template_ref=\"{mid}\") | "
                                f"类型={ctype} | CR {tmpl.challenge_rating} | HP {tmpl.hp_max} | AC {tmpl.ac} | "
                                f"先攻 {tmpl.initiative_bonus:+d}{gear_part} | 动作: {act_str}"
                            )
                except Exception:
                    pass
                try:
                    matched_templates = monster_store.match_templates_in_text(combined_scan, limit=3)
                    for tmpl in matched_templates:
                        if tmpl.monster_id in matched_monster_ids:
                            continue
                        matched_monster_ids.append(tmpl.monster_id)
                        lines.append(monster_store.format_template_brief(tmpl))
                except Exception:
                    pass

        # 2) 零延迟（<0.5ms 内存法术库与战术道具库）精确预取玩家本轮提及的 PHB 2024 法术与随身战术道具权威条文（100% 精准，省去战斗中连翻 lookup_rules）
        lib = getattr(self.tool_service, "library", None) if self.tool_service else None
        if query and lib is not None and hasattr(lib, "match_spells_in_text"):
            try:
                for sp in lib.match_spells_in_text(query, limit=3):
                    matched_spell_names.append(str(sp.get("name") or ""))
                    lines.append(lib.format_spell_brief(sp))
            except Exception:
                pass
        matched_item_names: List[str] = []
        if query:
            try:
                from item_effects import format_item_rule_brief, match_tactical_items_in_text

                for it_entry in match_tactical_items_in_text(query, limit=4):
                    matched_item_names.append(str(it_entry.get("name") or ""))
                    lines.append(format_item_rule_brief(it_entry))
            except Exception:
                pass

        # 3) 按需规则关键字检索（仅在玩家提及具体机制词或短句直查规则时才触发，彻底避免长段白话台词匹配到无关战役设定集）
        auto_n = int(os.getenv("RAG_AUTO_CONTEXT_RESULTS", "2") or "0")
        if (
            auto_n > 0
            and query
            and self.rag_engine
            and getattr(self.rag_engine, "is_ready", lambda: False)()
        ):
            has_real_search = callable(getattr(self.rag_engine, "search", None))
            search_fn = getattr(self.rag_engine, "search", None) or getattr(self.rag_engine, "query", None)
            mechanic_queries: List[str] = []
            for trigger, clean_q in self._CORE_MECHANIC_KEYWORDS:
                if trigger in query and clean_q not in mechanic_queries:
                    mechanic_queries.append(clean_q)
            effective_rag_query = ""
            if mechanic_queries:
                effective_rag_query = " ".join(mechanic_queries[:2])
            elif not has_real_search or (len(query) <= 24 and not matched_spell_names and not matched_item_names):
                effective_rag_query = query

            if callable(search_fn) and effective_rag_query:
                try:
                    raw_snippets = search_fn(effective_rag_query, n_results=min(auto_n, 2))
                    if lib is not None and hasattr(lib, "localize_rag_snippets"):
                        raw_snippets = lib.localize_rag_snippets(raw_snippets)
                    queries_used.append(effective_rag_query)
                except Exception:
                    raw_snippets = []
                for idx, item in enumerate((raw_snippets or [])[: min(auto_n, 2)], 1):
                    if isinstance(item, dict):
                        src = str(item.get("source") or "").strip()
                        hdg = str(item.get("heading") or item.get("title") or "").strip()
                        title = f"{src} ({hdg})" if src and hdg else (hdg or src or f"规则片段 {idx}")
                        body = item.get("content") or item.get("text") or ""
                        lines.append(f"[{idx}] {title}：{str(body).strip()[:420]}")
                    else:
                        lines.append(f"[{idx}] {str(item).strip()[:420]}")

        if not lines:
            return "", {
                "used": False,
                "snippet_count": 0,
                "queries": queries_used,
                "monster_templates": [],
                "spells": [],
            }

        meta = {
            "used": True,
            "snippet_count": len(lines),
            "queries": queries_used,
            "monster_templates": matched_monster_ids,
            "spells": matched_spell_names,
        }
        emit_turn_stream_event("rag.completed", {"status": "completed", **meta})
        return "\n".join(lines), meta

    def _allowed_tools_for_state(self, state: GameState) -> List[str]:
        names = ToolCatalog.allowed_tool_names(state)
        if state.encounter and state.encounter.active:
            logic = GameLogic(state)
            started = bool(state.encounter.turn_order_started)
            names = [
                n
                for n in names
                if (spec := TOOL_SPECS.get(n)) is None
                or (spec.allow_in_active_combat and (not started or spec.allow_after_initiative_started))
            ]
            partial_attack_in_progress = bool(
                int(state.encounter.turn_attacks_used or 0) > 0 and not state.encounter.turn_action_used
            )
            if state.encounter.turn_action_used:
                spent_action_tools = {"hide_actor", "search_hidden", "roll_skill_check"}
                if state.encounter.turn_bonus_action_used:
                    spent_action_tools.add("use_item")
                if not state.pending_spell_attacks and not logic.current_combatant_can_bonus_attack():
                    spent_action_tools.add("attack_target")
                names = [n for n in names if n not in spent_action_tools]
            elif partial_attack_in_progress:
                non_attack_actions = {"hide_actor", "search_hidden", "roll_skill_check"}
                if state.encounter.turn_bonus_action_used:
                    non_attack_actions.add("use_item")
                names = [n for n in names if n not in non_attack_actions]
            friendly_can_act = any(
                c.side in {"party", "ally"} and logic._combatant_can_take_turn(c)
                for c in state.encounter.combatants.values()
            )
            if not friendly_can_act and "advance_turn" in names:
                names = [n for n in names if n != "advance_turn"]
            has_pending_death_save = any(
                ch.hp_current <= 0
                and ch.defeat_state == "unconscious"
                and not ch.is_stable
                and state.encounter.auto_death_save_rounds.get(ch.character_id) != state.encounter.round_number
                for ch in state.characters.values()
            )
            if not has_pending_death_save and "roll_death_save" in names:
                names = [n for n in names if n != "roll_death_save"]
        return names

    @staticmethod
    def _compact_state_summary(raw_summary: str, limit: int = STATE_SUMMARY_MAX_CHARS) -> str:
        """按完整行与头尾核心板块裁剪超长 state_summary：既不从中间腰斩队员角色卡/参战单位行，又保留尾部最新日志动态。"""
        text = str(raw_summary or "")
        if len(text) <= limit:
            return text
        single_line_cap = max(600, limit // 3)
        normalized_lines: List[str] = []
        for line in text.splitlines():
            if len(line) > single_line_cap:
                marker = " … "
                avail = max(120, single_line_cap - len(marker))
                head_len = avail // 2
                tail_len = avail - head_len
                line = f"{line[:head_len]}{marker}{line[-tail_len:]}"
            normalized_lines.append(line)
        compact_text = "\n".join(normalized_lines)
        if len(compact_text) <= limit:
            return compact_text

        divider = "...（中段次要历史状态行已省略）..."
        head_budget = int((limit - len(divider) - 4) * 0.68)
        tail_budget = max(240, limit - len(divider) - 4 - head_budget)

        head_lines: List[str] = []
        head_used = 0
        head_idx = 0
        while head_idx < len(normalized_lines):
            ln = normalized_lines[head_idx]
            if head_used + len(ln) + 1 > head_budget and head_lines:
                break
            head_lines.append(ln)
            head_used += len(ln) + 1
            head_idx += 1

        tail_lines_rev: List[str] = []
        tail_used = 0
        tail_idx = len(normalized_lines) - 1
        while tail_idx >= head_idx:
            ln = normalized_lines[tail_idx]
            if tail_used + len(ln) + 1 > tail_budget and tail_lines_rev:
                break
            if tail_used + len(ln) + 1 > tail_budget:
                break
            tail_lines_rev.append(ln)
            tail_used += len(ln) + 1
            tail_idx -= 1

        tail_lines = list(reversed(tail_lines_rev))
        merged = "\n".join([*head_lines, divider, *tail_lines]) if tail_lines else "\n".join([*head_lines, divider])
        return merged[:limit]

    def _compile_turn_context_bundle(
        self,
        state: GameState,
        user_input: str,
        *,
        rag_context: str = "",
        combat_flow: Optional[Dict[str, Any]] = None,
        initial_state_dict: Optional[Dict[str, Any]] = None,
        include_session_context: bool = True,
    ) -> tuple[str, str, List[str], Dict[str, Any]]:
        """单次编译本回合的指令提示词与会话增量元数据，消除每回合双倍计算状态摘要、编年史与战术指引。"""
        phase = ToolCatalog.effective_phase(state)
        allowed = self._allowed_tools_for_state(state)
        logic = GameLogic(state)
        state_summary = self._compact_state_summary(logic.get_state_summary(), PROMPT_CONTEXT_MAX_CHARS)
        recent_history, anchored_cutoff = render_anchored_recent_history(state)
        chronicle = compile_campaign_chronicle(
            state,
            max_chars=CHRONICLE_CONTEXT_MAX_CHARS,
            recent_chat_window=12,
            anchored_cutoff=anchored_cutoff,
        )
        recalled_chapters = format_recalled_chapter_archives(state, query_text=user_input)
        clipped_rag = self._clip_head(str(rag_context or ""), PROMPT_CONTEXT_MAX_CHARS)
        can_advance_clock = "advance_world_clock" in allowed
        can_record_world = "record_world_entry" in allowed
        world_ctx = state.world.context(user_input, max_chars=WORLD_CONTEXT_MAX_CHARS, separate_active_clocks=True)
        focus_ids = state.world.focus_ids(user_input)
        world_focus_hint = "、".join(focus_ids) if focus_ids else ""
        agenda_ctx = agenda_context(state, can_advance=can_advance_clock, can_record=can_record_world)
        flow_obj = combat_flow or initial_flow(state)
        scope = narrative_scope(state, flow_obj, initial_state_dict)
        in_combat_flag = bool((state.encounter and state.encounter.active) or flow_obj.get("combat"))
        full_combat_guide = combat_guidance(state, flow_obj, initial_state_dict) if in_combat_flag else ""
        rag_enabled = bool(self.rag_engine and getattr(self.rag_engine, "is_ready", lambda: False)())

        instruction = build_dm_instruction(
            state_summary=state_summary,
            recent_history=recent_history,
            campaign_chronicle=chronicle,
            rag_enabled=rag_enabled,
            retrieved_context=clipped_rag,
            phase_name=phase,
            phase_objective=ToolCatalog.phase_objective(phase),
            reply_min_chars=int(state.campaign.reply_min_chars or 0),
            reply_max_chars=int(state.campaign.reply_max_chars or 0),
            pacing_scope=scope,
            world_context=world_ctx,
            agenda_context=agenda_ctx,
            world_focus_hint=world_focus_hint,
            recalled_chapter_context=recalled_chapters,
        )
        if full_combat_guide:
            instruction = instruction + "\n\n" + full_combat_guide

        if not include_session_context:
            return phase, instruction, allowed, {}

        base_hist = (
            (initial_state_dict.get("chat_history") or [])
            if isinstance(initial_state_dict, dict)
            else (state.chat_history or [])
        )
        visible: List[tuple[str, str]] = []
        for m in base_hist:
            mkind = m.get("kind") if isinstance(m, dict) else getattr(m, "kind", "")
            if mkind == "tool_result":
                continue
            mrole = str((m.get("role") if isinstance(m, dict) else getattr(m, "role", "")) or "")
            mcontent = str((m.get("content") if isinstance(m, dict) else getattr(m, "content", "")) or "")
            visible.append((mrole, mcontent))

        comp_win = int(state.campaign.compaction.window_number or 0)
        curr_sig = f"w{comp_win}:" + hashlib.sha256(
            json.dumps(visible, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:16]
        has_prev_pair = len(visible) >= 2 and visible[-2][0] == "user" and visible[-1][0] == "assistant"
        prev_sig = (
            f"w{comp_win}:"
            + hashlib.sha256(
                json.dumps(visible[:-2], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ).hexdigest()[:16]
            if has_prev_pair
            else ""
        )
        chapter_archive_sig = "|".join(
            f"{arc.chapter_number}:{arc.archive_id}"
            for arc in (state.campaign.compaction.chapter_archives or [])
        )
        world_entries_map = state.world.entry_lines_snapshot(separate_active_clocks=True)
        turn_tail = build_dm_turn_tail(
            state_summary=state_summary,
            retrieved_context=clipped_rag,
            phase_name=phase,
            phase_objective=ToolCatalog.phase_objective(phase),
            reply_min_chars=int(state.campaign.reply_min_chars or 0),
            reply_max_chars=int(state.campaign.reply_max_chars or 0),
            pacing_scope=scope,
            agenda_context=agenda_ctx,
            world_focus_hint=world_focus_hint,
            recalled_chapter_context=recalled_chapters,
        )
        if full_combat_guide:
            turn_tail = turn_tail + "\n\n" + full_combat_guide

        compact_combat_tail = ""
        if in_combat_flag:
            compact_parts = [logic.get_live_tactical_delta()]
            if world_focus_hint:
                compact_parts.append(f"本轮关联世界档案焦点：{world_focus_hint}")
            if clipped_rag:
                compact_parts.append(f"本回合已检索到的规则参考：\n{clipped_rag}")
            compact_parts.append(combat_guidance(state, flow_obj, initial_state_dict, compact=True))
            compact_combat_tail = "\n\n".join(p for p in compact_parts if p)

        base_game_id = (
            str(initial_state_dict.get("game_id") or initial_state_dict.get("title") or "")
            if isinstance(initial_state_dict, dict)
            else ""
        ) or str(state.game_id or state.title or "default-game")

        session_ctx = {
            "game_id": base_game_id,
            "curr_history_sig": curr_sig,
            "has_prev_pair": has_prev_pair,
            "prev_history_sig": prev_sig,
            "prev_user_input": visible[-2][1] if has_prev_pair else "",
            "prev_assistant_reply": visible[-1][1] if has_prev_pair else "",
            "curr_user_input": str(user_input or ""),
            "chronicle": chronicle,
            "chapter_archive_sig": chapter_archive_sig,
            "world_context": world_ctx,
            "world_entries_map": world_entries_map,
            "turn_tail": turn_tail,
            "compact_combat_turn_tail": compact_combat_tail,
            "in_combat": in_combat_flag,
        }
        return phase, instruction, allowed, session_ctx

    def _build_instruction_for_state(
        self,
        state: GameState,
        user_input: str,
        *,
        rag_context: str = "",
        combat_flow: Optional[Dict[str, Any]] = None,
        initial_state_dict: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, str, List[str]]:
        phase, instruction, allowed, _ = self._compile_turn_context_bundle(
            state,
            user_input,
            rag_context=rag_context,
            combat_flow=combat_flow,
            initial_state_dict=initial_state_dict,
            include_session_context=False,
        )
        return phase, instruction, allowed

    def _build_session_context(
        self,
        state: GameState,
        user_input: str,
        *,
        rag_context: str = "",
        combat_flow: Optional[Dict[str, Any]] = None,
        initial_state_dict: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        _, _, _, session_ctx = self._compile_turn_context_bundle(
            state,
            user_input,
            rag_context=rag_context,
            combat_flow=combat_flow,
            initial_state_dict=initial_state_dict,
            include_session_context=True,
        )
        return session_ctx

    @staticmethod
    def _clip_tail(text: str, limit: int = PROMPT_CONTEXT_MAX_CHARS) -> str:
        raw = str(text or "")
        return raw if len(raw) <= limit else raw[-limit:]

    @staticmethod
    def _clip_head(text: str, limit: int = PROMPT_CONTEXT_MAX_CHARS) -> str:
        raw = str(text or "")
        return raw if len(raw) <= limit else raw[:limit]

    def _prepare_context(self, raw_state: Dict[str, Any]) -> Dict[str, Any]:
        """Helper to build the system instruction and phase context for a state snapshot."""
        state = GameState.model_validate(raw_state["game_state"])
        user_input = str(raw_state.get("user_input", ""))
        rag_context = self._clip_head(str(raw_state.get("rag_context", "")), PROMPT_CONTEXT_MAX_CHARS)
        logic = GameLogic(state)
        state_summary = self._compact_state_summary(logic.get_state_summary(), PROMPT_CONTEXT_MAX_CHARS)
        recent_history, anchored_cutoff = render_anchored_recent_history(state, max_chars=PROMPT_CONTEXT_MAX_CHARS)
        campaign_memory = compile_campaign_chronicle(
            state,
            max_chars=CHRONICLE_CONTEXT_MAX_CHARS,
            recent_chat_window=12,
            anchored_cutoff=anchored_cutoff,
        )
        phase, instruction, allowed = self._build_instruction_for_state(
            state,
            user_input,
            rag_context=rag_context,
            combat_flow=raw_state.get("combat_flow"),
            initial_state_dict=raw_state.get("initial_game_state"),
        )
        return {
            "phase": phase,
            "instruction": instruction,
            "allowed_tools": allowed,
            "state_summary": state_summary,
            "recent_history": recent_history,
            "campaign_memory": campaign_memory,
            "rag_context": rag_context,
        }

    @staticmethod
    def _format_validation_error(tool_name: str, exc: ValidationError) -> str:
        parts: List[str] = []
        for issue in exc.errors()[:4]:
            loc = ".".join(str(x) for x in issue.get("loc", ())) or "args"
            msg = str(issue.get("msg") or "invalid value")
            parts.append(f"{loc}: {msg}")
        return f"工具 {tool_name} 参数校验失败：{'；'.join(parts)}"

    @classmethod
    def _validate_tool_args(
        cls,
        tool_name: str,
        tool_args: Dict[str, Any],
        method: Optional[Any] = None,
    ) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        raw = dict(tool_args or {})
        if INVALID_TOOL_ARGS_KEY in raw:
            return None, f"工具 {tool_name} 参数 JSON 解析失败：{raw[INVALID_TOOL_ARGS_KEY]}"
        spec = TOOL_SPECS.get(tool_name)
        if spec is None:
            return raw, None
        try:
            validated = spec.args_schema.model_validate(raw)
        except ValidationError as exc:
            return None, cls._format_validation_error(tool_name, exc)

        # WORLD_TOOLS 内部依赖嵌套模型的 model_fields_set 保留既有 links/actor_id/evidence_id
        if tool_name in WORLD_TOOLS:
            allowed_keys = set(spec.args_schema.model_fields.keys())
            return {k: v for k, v in raw.items() if k in allowed_keys}, None

        dumped = validated.model_dump()
        fields_set = set(validated.model_fields_set)
        if method is None:
            return {
                k: dumped[k]
                for k, finfo in spec.args_schema.model_fields.items()
                if k in fields_set or finfo.is_required()
            }, None

        try:
            sig = inspect.signature(method)
        except (TypeError, ValueError):
            return {
                k: dumped[k]
                for k, finfo in spec.args_schema.model_fields.items()
                if k in fields_set or finfo.is_required()
            }, None

        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            return {
                k: dumped[k]
                for k, finfo in spec.args_schema.model_fields.items()
                if k in fields_set or finfo.is_required()
            }, None

        bound: Dict[str, Any] = {}
        for pname, param in sig.parameters.items():
            if pname in ("self", "state") or pname not in dumped:
                continue
            if pname in fields_set or param.default is inspect.Parameter.empty:
                bound[pname] = dumped[pname]
        return bound, None

    @staticmethod
    def _select_combat_actor_batch(
        tool_calls: List[Dict[str, Any]],
        state: GameState,
    ) -> List[Dict[str, Any]]:
        """战斗中仅允许在同一名当前行动者的回合内微合批（至多 5 步，遇到 advance_turn 或检定边界即停，绝不跨行动者盲算）。"""
        encounter = state.encounter
        current = encounter.get_current_combatant() if encounter and encounter.active else None
        if current is None:
            return []

        valid_actor_keys = {
            str(current.combatant_id or "").strip().casefold(),
            str(current.name or "").strip().casefold(),
        }
        if current.linked_character_id:
            valid_actor_keys.add(str(current.linked_character_id).strip().casefold())
            linked_char = state.characters.get(current.linked_character_id)
            if linked_char and linked_char.name:
                valid_actor_keys.add(linked_char.name.strip().casefold())
        valid_actor_keys.discard("")

        selected: List[Dict[str, Any]] = []
        cast_count = 0
        save_count = 0
        adjust_hp_count = 0
        must_end_or_advance = False

        for tc in tool_calls:
            if len(selected) >= 8:
                break
            name = str(tc.get("name") or "")
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            spec = TOOL_SPECS.get(name)
            role = spec.combat_batch_role if spec is not None else "none"

            if role == "turn_end":
                selected.append(tc)
                break

            if must_end_or_advance:
                break

            if role == "hp_followup":
                prev_name = str(selected[-1].get("name") or "") if selected else ""
                # 允许本行动者回合内已知数值的 HP 结算（如紧随 use_feature 圣疗，或紧接上一轮伤害骰返回后的 [adjust_hp, remove_status, end_encounter] 收尾）
                if adjust_hp_count >= 2 or prev_name in {"roll_saving_throw", "roll_skill_check"}:
                    break
                adjust_hp_count += 1
                selected.append(tc)
                continue

            if role not in {"prep", "action", "stop_check"}:
                break

            if name == "add_inventory_item":
                c_ref = str(args.get("character_ref") or "").strip().casefold()
                from_ref = str(args.get("transfer_from_ref") or "").strip().casefold()
                if (c_ref and c_ref not in valid_actor_keys) and (not from_ref or from_ref not in valid_actor_keys):
                    break

            if name == "roll_saving_throw":
                raw_src = str(args.get("source_ref") or "").strip().casefold()
                if raw_src and raw_src not in valid_actor_keys:
                    break
                if save_count >= 4:
                    break
                save_count += 1

            actor_field = spec.combat_actor_arg if spec is not None else ""
            if actor_field:
                raw_ref = str(args.get(actor_field) or "").strip().casefold()
                if not raw_ref or raw_ref not in valid_actor_keys:
                    break

            if name == "cast_spell":
                if cast_count >= 1:
                    break
                cast_count += 1

            selected.append(tc)
            if role == "stop_check":
                must_end_or_advance = True

        return selected

    @classmethod
    def _select_executable_tool_batch(
        cls,
        tool_calls: List[Dict[str, Any]],
        state: Optional[GameState] = None,
    ) -> List[Dict[str, Any]]:
        if len(tool_calls) <= 1:
            return list(tool_calls)

        in_combat = bool(state is not None and state.encounter and state.encounter.active)
        dynamic_batch_safe = set(BATCH_SAFE_TOOLS)
        if state is not None and not in_combat and not state.active_spell_effects:
            dynamic_batch_safe.add("advance_time")

        first_name = str(tool_calls[0].get("name") or "")
        combat_actor_batch: List[Dict[str, Any]] = []
        if in_combat and state is not None:
            combat_actor_batch = cls._select_combat_actor_batch(tool_calls, state)

        # 模式 1：以只读查询/场景切换/记账工具开头
        if first_name in dynamic_batch_safe:
            selected: List[Dict[str, Any]] = []
            only_prep_so_far = True
            check_count = 0
            seen_check_keys: set[tuple[str, str, str]] = set()
            for tc in tool_calls:
                name = str(tc.get("name") or "")
                if len(selected) >= MAX_SAFE_BATCH_SIZE:
                    break
                if check_count == 0 and name in dynamic_batch_safe:
                    selected.append(tc)
                    if name not in PRE_CHECK_PREP_TOOLS:
                        only_prep_so_far = False
                    continue
                # 允许非战斗场景下“end_hiding / register_scene_actor 等前置准备 -> 单个 cast_spell”同批一次性结算，施法后立即停下供 DM 查看豁免/效果
                if not in_combat and only_prep_so_far and check_count == 0 and name == "cast_spell":
                    selected.append(tc)
                    break
                # 允许非战斗场景下“set_scene / advance_time 等前置准备 -> 1~3 个队伍同步技能/潜行检定”一并执行，检定后立即停下看点数
                if not in_combat and only_prep_so_far and name in SIMULTANEOUS_CHECK_TOOLS and check_count < MAX_SIMULTANEOUS_CHECKS:
                    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                    ckey = (
                        name,
                        str(args.get("actor_ref") or "").strip().casefold(),
                        str(args.get("skill_name") or args.get("target_ref") or "").strip().casefold(),
                    )
                    if ckey in seen_check_keys:
                        break
                    seen_check_keys.add(ckey)
                    selected.append(tc)
                    check_count += 1
                    continue
                break
            if len(combat_actor_batch) > len(selected):
                return combat_actor_batch
            return selected or [tool_calls[0]]

        if len(combat_actor_batch) > 1:
            return combat_actor_batch

        # 模式 2：非战斗下队伍多角色/多维度的同步技能或潜行检定（上限 3 次，结算完立即停下供 DM 依据真实骰点裁定，不跨入结果落盘）
        if not in_combat and first_name in SIMULTANEOUS_CHECK_TOOLS:
            selected_checks: List[Dict[str, Any]] = []
            seen_keys: set[tuple[str, str, str]] = set()
            for tc in tool_calls:
                name = str(tc.get("name") or "")
                if name not in SIMULTANEOUS_CHECK_TOOLS or len(selected_checks) >= MAX_SIMULTANEOUS_CHECKS:
                    break
                args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                ckey = (
                    name,
                    str(args.get("actor_ref") or "").strip().casefold(),
                    str(args.get("skill_name") or args.get("target_ref") or "").strip().casefold(),
                )
                if ckey in seen_keys:
                    break
                seen_keys.add(ckey)
                selected_checks.append(tc)
            return selected_checks or [tool_calls[0]]

        return [tool_calls[0]]

    def _execute_single_tool(
        self,
        state: GameState,
        tool_name: str,
        tool_args: Dict[str, Any],
        allowed_tools: Sequence[str],
    ) -> AgentToolExecution:
        if tool_name not in allowed_tools:
            return AgentToolExecution(ok=False, error=f"当前阶段不允许调用工具：{tool_name}")
        method = getattr(self.tool_service, tool_name, None)
        if not callable(method):
            return AgentToolExecution(ok=False, error=f"未注册的工具：{tool_name}")
        validated_args, validation_error = self._validate_tool_args(tool_name, tool_args, method=method)
        if validation_error:
            return AgentToolExecution(ok=False, error=validation_error)
        with tool_roll_context(tool_name=tool_name) as roll_outcome:
            try:
                execution = method(state, **dict(validated_args or {}))
            except GraphInterrupt:
                raise
            except Exception as exc:
                return AgentToolExecution(ok=False, error=str(exc))
            if not isinstance(execution, AgentToolExecution):
                roll_outcome["ok"] = True
                return AgentToolExecution(ok=True, payload={"result": execution})
            roll_outcome["ok"] = bool(execution.ok)
            return execution

    @staticmethod
    def _dm_controlled_turn_pending(graph_state: Dict[str, Any]) -> bool:
        if graph_state.get("turn_status") in {"failed", "cancelled", "input_required", "rule_conflict", "rules_feedback"}:
            return False
        state = GameState.model_validate(graph_state["game_state"])
        encounter = state.encounter
        if not encounter or not encounter.active:
            return False
        flow = dict(graph_state.get("combat_flow") or initial_flow(state))
        if handoff_ready(state, flow):
            return False
        current = encounter.get_current_combatant()
        if not current:
            return False
        logic = GameLogic(state)
        current_ref = current.linked_character_id or (current.combatant_id if current.is_companion else "")
        if current_ref and state.is_player_controlled(current_ref) and logic._combatant_can_take_turn(current):
            return False
        has_friendly_actor = any(
            c.side in {"party", "ally"} and logic._combatant_can_take_turn(c)
            for c in encounter.combatants.values()
        )
        has_enemy_actor = any(
            c.side == "enemy" and logic._combatant_can_take_turn(c)
            for c in encounter.combatants.values()
        )
        return has_friendly_actor and has_enemy_actor

    # -----------------------------------------------------------------------
    # Graph Nodes (5 nodes total)
    # -----------------------------------------------------------------------

    def _node_prepare_turn(self, graph_state: DMTurnState) -> Dict[str, Any]:
        state = GameState.model_validate(graph_state["game_state"])
        user_input = str(graph_state.get("user_input") or "")
        state_delta = dict(graph_state.get("state_delta") or {})
        world_prep_plan_id = ""
        world_prep_token_usage: Dict[str, Any] = {}
        compaction_task_id = ""
        compaction_token_usage: Dict[str, Any] = {}
        compaction_marker: Optional[Dict[str, Any]] = None

        if graph_state.get("mode", "start") == "start" and self.compaction_queue is not None:
            peeked_comp = self.compaction_queue.peek_if_ready(state.game_id)
            if peeked_comp is not None:
                cand_task_id, candidate = peeked_comp
                # 活跃战斗进行中暂缓安装普通章内滚动检查点，避免战斗中途刷新热会话前缀
                if not (state.encounter and state.encounter.active and candidate.kind == "rolling"):
                    applied_comp = apply_compaction_candidate(state, candidate)
                    if applied_comp is None:
                        self.compaction_queue.acknowledge(state.game_id, cand_task_id)
                    else:
                        compaction_task_id = cand_task_id
                        if applied_comp.get("patch"):
                            state_delta = merge_patch(state_delta, applied_comp["patch"])
                        if isinstance(applied_comp.get("token_usage"), dict):
                            compaction_token_usage = dict(applied_comp["token_usage"])
                        after_vis = int(applied_comp.get("after_visible_count") or 0)
                        if after_vis > 0:
                            compaction_marker = {
                                "kind": str(applied_comp.get("kind") or "rolling"),
                                "window_number": int(applied_comp.get("window_number") or 0),
                                "chapter_number": int(applied_comp.get("chapter_number") or 0),
                                "after_visible_count": after_vis,
                            }

        if graph_state.get("mode", "start") == "start" and state.campaign.preparation_enabled and self.world_prep is not None:
            peek_fn = getattr(self.world_prep, "peek_if_ready", None)
            if callable(peek_fn):
                peeked = peek_fn(state.game_id)
                if peeked is not None:
                    world_prep_plan_id, plan = peeked
                    monster_store = getattr(self.tool_service, "monster_storage", None)
                    prep_outcome = apply_world_prep(state, plan, monster_storage=monster_store)
                    if prep_outcome.get("patch"):
                        state_delta = merge_patch(state_delta, prep_outcome["patch"])
                    if isinstance(prep_outcome.get("token_usage"), dict):
                        world_prep_token_usage = dict(prep_outcome["token_usage"])
            else:
                consumed = self.world_prep.consume_if_ready(state)
                if isinstance(consumed, dict) and consumed.get("patch"):
                    state_delta = merge_patch(state_delta, consumed["patch"])
                if isinstance(consumed, dict) and isinstance(consumed.get("token_usage"), dict):
                    world_prep_token_usage = dict(consumed["token_usage"])

        rag_context, rag_meta = self._retrieve_rules(user_input, state=state)
        flow = initial_flow(state)
        phase, instruction, allowed, session_context = self._compile_turn_context_bundle(
            state,
            user_input,
            rag_context=rag_context,
            combat_flow=flow,
            initial_state_dict=graph_state.get("initial_game_state"),
            include_session_context=True,
        )
        prep_meta: Dict[str, Any] = {
            "phase": phase,
            "allowed_tools_count": len(allowed),
            "rag_used": rag_meta.get("used", False),
        }
        if compaction_marker is not None:
            prep_meta["compaction_marker"] = compaction_marker
        trace = NodeTrace(
            node_name="prepare_turn",
            status="completed",
            summary=f"阶段={phase}，可用工具 {len(allowed)} 个",
            metadata=prep_meta,
        ).model_dump(mode="json")
        emit_turn_stream_event("turn.node", {"node_name": "prepare_turn", "status": "completed", "metadata": trace["metadata"]})
        return {
            "game_state": state.model_dump(mode="json"),
            "state_delta": state_delta,
            "world_prep_plan_id": world_prep_plan_id,
            "world_prep_token_usage": world_prep_token_usage,
            "compaction_task_id": compaction_task_id,
            "compaction_token_usage": compaction_token_usage,
            "phase": phase,
            "instruction": instruction,
            "session_context": session_context,
            "allowed_tools": allowed,
            "combat_flow": flow,
            "rag_context": rag_context,
            "rag_metadata": rag_meta,
            "messages": [HumanMessage(content=user_input)],
            "node_traces": [*(graph_state.get("node_traces") or []), trace],
            "step_count": 0,
            "consecutive_tool_errors": 0,
            "enemy_turn_nudges": 0,
            "narration_cap_nudge_sent": False,
            "turn_status": "completed",
        }

    def _invoke_model_with_streaming(
        self,
        bound_model: Any,
        messages: List[BaseMessage],
        *,
        tools_count: int = 0,
    ) -> AIMessage:
        remaining_turn_seconds(self.cli_timeout_s)
        max_attempts = 2
        last_exc: Optional[Exception] = None
        for attempt in range(max_attempts):
            remaining_turn_seconds(self.cli_timeout_s)
            emit_turn_stream_event("agent.output.started", {"stage": "dm_model", "attempt": attempt + 1})
            try:
                if hasattr(bound_model, "stream") and callable(bound_model.stream):
                    accumulated: Any = None
                    try:
                        for chunk in bound_model.stream(messages):
                            accumulated = chunk if accumulated is None else (accumulated + chunk)
                            delta = _extract_text(getattr(chunk, "content", ""))
                            if delta:
                                emit_turn_stream_event("agent.output.delta", {"stage": "dm_model", "text": delta})
                    except Exception as stream_exc:
                        # 兼容极少数不支持 stream_options={"include_usage": True} 的旧式本地代理
                        if accumulated is None and "stream_options" in str(stream_exc).casefold() and hasattr(bound_model, "invoke"):
                            ai_msg = bound_model.invoke(messages)
                            text = _extract_text(getattr(ai_msg, "content", ""))
                            if text:
                                emit_turn_stream_event("agent.output.delta", {"stage": "dm_model", "text": text})
                            remaining_turn_seconds(self.cli_timeout_s)
                            record_model_usage(
                                ai_msg,
                                prompt_messages=messages,
                                tools_count=tools_count,
                                stage="dm_model",
                            )
                            emit_turn_stream_event("agent.output.completed", {"stage": "dm_model"})
                            return ai_msg
                        raise
                    ai_msg = (
                        accumulated
                        if isinstance(accumulated, AIMessage)
                        else AIMessage(
                            content=_extract_text(getattr(accumulated, "content", "")),
                            tool_calls=list(getattr(accumulated, "tool_calls", None) or []),
                            usage_metadata=getattr(accumulated, "usage_metadata", None),
                            response_metadata=getattr(accumulated, "response_metadata", None) or {},
                        )
                    )
                else:
                    ai_msg = bound_model.invoke(messages)
                    text = _extract_text(getattr(ai_msg, "content", ""))
                    if text:
                        emit_turn_stream_event("agent.output.delta", {"stage": "dm_model", "text": text})
                remaining_turn_seconds(self.cli_timeout_s)
                record_model_usage(
                    ai_msg,
                    prompt_messages=messages,
                    tools_count=tools_count,
                    stage="dm_model",
                )
                emit_turn_stream_event("agent.output.completed", {"stage": "dm_model"})
                return ai_msg
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < max_attempts and _is_transient_error(exc):
                    emit_turn_stream_event("agent.output.retrying", {"stage": "dm_model", "attempt": attempt + 2, "reason": str(exc)[:160]})
                    time.sleep(0.5)
                    continue
                raise
        raise last_exc or RuntimeError("Model invocation failed.")

    _invoke_dm_model = _invoke_model_with_streaming

    def _node_dm_step(self, graph_state: DMTurnState) -> Dict[str, Any]:
        state = GameState.model_validate(graph_state["game_state"])
        user_input = str(graph_state.get("user_input") or "")
        current_phase = ToolCatalog.effective_phase(state)
        allowed = self._allowed_tools_for_state(state)
        cached_instruction = str(graph_state.get("instruction") or "")
        # 回合内工具循环期间冻结首部 SystemMessage 以保证 >95% 的 KV Cache 前缀命中；
        # 实时状态与战斗动作经济变化已通过尾部 ToolMessage.live_state 注入近因注意力区。仅当跨出建卡/选模组/升级引导阶段时刷新首部 SystemMessage。
        setup_phases = {"character_creation", "party_creation", "adventure_selection", "level_up"}
        prev_phase = str(graph_state.get("phase") or "")
        if cached_instruction and (
            current_phase == prev_phase
            or (current_phase not in setup_phases and prev_phase not in setup_phases)
        ):
            phase = current_phase
            instruction = cached_instruction
            session_context = dict(graph_state.get("session_context") or {})
        else:
            phase, instruction, allowed, session_context = self._compile_turn_context_bundle(
                state,
                user_input,
                rag_context=str(graph_state.get("rag_context") or ""),
                combat_flow=graph_state.get("combat_flow"),
                initial_state_dict=graph_state.get("initial_game_state"),
                include_session_context=True,
            )
        at_step_cap = bool(graph_state.get("narration_cap_nudge_sent"))
        structured_tools = (
            []
            if at_step_cap
            else [tool for tool in ToolCatalog.build_tools(state, lambda _n, _a: "") if tool.name in allowed]
        )
        model = self._create_model()
        bound = model.bind_tools(structured_tools) if hasattr(model, "bind_tools") and structured_tools else model
        if hasattr(bound, "bind"):
            try:
                bind_kwargs: Dict[str, Any] = {"timeout": remaining_turn_seconds(self.cli_timeout_s)}
                if isinstance(model, CodingAgentCLIChatModel) and session_context:
                    bind_kwargs["session_context"] = session_context
                bound = bound.bind(**bind_kwargs)
            except Exception:
                pass

        messages: List[BaseMessage] = [SystemMessage(content=instruction), *(graph_state.get("messages") or [])]
        invoke_fn = self._invoke_model_with_streaming
        try:
            sig = inspect.signature(invoke_fn)
            accepts_tools_count = "tools_count" in sig.parameters
        except (TypeError, ValueError):
            accepts_tools_count = False
        ai_msg = (
            invoke_fn(bound, messages, tools_count=len(structured_tools))
            if accepts_tools_count
            else invoke_fn(bound, messages)
        )

        node_traces = list(graph_state.get("node_traces") or [])
        tool_calls = list(getattr(ai_msg, "tool_calls", None) or [])
        if at_step_cap and tool_calls:
            ai_msg = AIMessage(
                content=_extract_text(ai_msg.content),
                tool_calls=[],
                id=getattr(ai_msg, "id", None),
            )
            tool_calls = []
        elif len(tool_calls) > 1:
            selected_calls = self._select_executable_tool_batch(tool_calls, state=state)
            if len(selected_calls) < len(tool_calls):
                ai_msg = AIMessage(
                    content=_extract_text(ai_msg.content),
                    tool_calls=selected_calls,
                    id=getattr(ai_msg, "id", None),
                )
                batch_trace = NodeTrace(
                    node_name="agent.dm.tool_batch_serialized",
                    status="completed",
                    summary=(
                        f"单步串行执行首个工具：{selected_calls[0].get('name', '')}"
                        if len(selected_calls) == 1
                        else f"同批执行 {len(selected_calls)} 个只读/记账工具，截断后续 {len(tool_calls) - len(selected_calls)} 个调用"
                    ),
                    metadata={
                        "kept_count": len(selected_calls),
                        "dropped_count": len(tool_calls) - len(selected_calls),
                        "tool_name": selected_calls[0].get("name", ""),
                        "kept_tools": [str(c.get("name") or "") for c in selected_calls],
                    },
                ).model_dump(mode="json")
                node_traces.append(batch_trace)
                emit_turn_stream_event("turn.node", {"node_name": "agent.dm.tool_batch_serialized", "status": "completed", "metadata": batch_trace["metadata"]})
                tool_calls = selected_calls

        step_summary = (
            "生成叙事回复"
            if not tool_calls
            else f"工具调用：{tool_calls[0].get('name', '')}"
            if len(tool_calls) == 1
            else f"批量工具调用：{', '.join(str(c.get('name') or '') for c in tool_calls)}"
        )
        step_trace = NodeTrace(
            node_name="dm_step",
            status="completed",
            summary=step_summary,
            metadata={"phase": phase, "has_tool_call": bool(tool_calls), "tool_call_count": len(tool_calls)},
        ).model_dump(mode="json")
        node_traces.append(step_trace)
        emit_turn_stream_event("turn.node", {"node_name": "dm_step", "status": "completed", "metadata": step_trace["metadata"]})

        return {
            "phase": phase,
            "instruction": instruction,
            "session_context": session_context,
            "allowed_tools": allowed,
            "messages": [ai_msg],
            "final_response": _extract_text(ai_msg.content) if not tool_calls else graph_state.get("final_response", ""),
            "node_traces": node_traces,
        }

    def _route_after_dm_step(self, graph_state: DMTurnState) -> str:
        messages = graph_state.get("messages") or []
        last = messages[-1] if messages else None
        tool_calls = list(getattr(last, "tool_calls", None) or []) if isinstance(last, AIMessage) else []
        if tool_calls and int(graph_state.get("step_count") or 0) < MAX_TOOL_STEPS:
            return "execute_tool"
        return "check_mechanics"

    def _node_execute_tool(self, graph_state: DMTurnState) -> Dict[str, Any]:
        messages = graph_state.get("messages") or []
        last = messages[-1]
        pending_calls = list(getattr(last, "tool_calls", None) or [])
        tool_call = pending_calls[0]
        tool_name = str(tool_call.get("name") or "")
        tool_args = dict(tool_call.get("args") or {})
        tool_call_id = str(tool_call.get("id") or f"call-{uuid4().hex[:8]}")

        state = GameState.model_validate(graph_state["game_state"])
        allowed = list(graph_state.get("allowed_tools") or self._allowed_tools_for_state(state))
        step_count = int(graph_state.get("step_count") or 0) + 1
        node_traces = list(graph_state.get("node_traces") or [])

        # 1. Special interactive tool: request_player_choice
        if len(pending_calls) == 1 and tool_name == "request_player_choice":
            validated_choice, choice_err = self._validate_tool_args(tool_name, tool_args)
            if choice_err:
                err_msg = ToolMessage(
                    content=json.dumps({"ok": False, "error": choice_err}, ensure_ascii=False),
                    tool_call_id=tool_call_id,
                    name=tool_name,
                )
                consecutive = int(graph_state.get("consecutive_tool_errors") or 0) + 1
                out_err: Dict[str, Any] = {
                    "messages": [err_msg],
                    "step_count": step_count,
                    "consecutive_tool_errors": consecutive,
                }
                if consecutive >= 3:
                    out_err["turn_status"] = "failed"
                    out_err["final_response"] = f"连续工具调用失败，本回合已回滚：{choice_err}"
                return out_err
            choice_args = dict(validated_choice or {})
            prompt = str(choice_args.get("prompt") or "请做出你的选择。").strip() or "请做出你的选择。"
            options = [str(opt).strip() for opt in (choice_args.get("options") or []) if str(opt).strip()]
            allow_free_text = bool(choice_args.get("allow_free_text", True))
            reason = str(choice_args.get("reason") or "")
            selected = interrupt({
                "kind": "player_choice",
                "phase": graph_state.get("phase") or ToolCatalog.effective_phase(state),
                "prompt": prompt,
                "details": {
                    "options": options,
                    "allow_free_text": allow_free_text,
                    "allow_cancel": True,
                    "reason": reason,
                },
            })
            answer = str(selected.get("message", "") if isinstance(selected, dict) else selected).strip()
            if answer.casefold() in CANCEL_INPUTS:
                return {
                    "turn_status": "cancelled",
                    "final_response": "已取消本次抉择，未修改游戏状态。",
                    "step_count": step_count,
                }
            tool_msg = ToolMessage(
                content=json.dumps({"ok": True, "choice": answer}, ensure_ascii=False),
                tool_call_id=tool_call_id,
                name=tool_name,
            )
            return {
                "messages": [tool_msg],
                "step_count": step_count,
                "consecutive_tool_errors": 0,
            }

        # 2. Special rule-conflict tool: roll back staged mutations and return crisp rules feedback
        if len(pending_calls) == 1 and tool_name == "report_rule_conflict":
            validated_conflict, conflict_err = self._validate_tool_args(tool_name, tool_args)
            if conflict_err:
                err_msg = ToolMessage(
                    content=json.dumps({"ok": False, "error": conflict_err}, ensure_ascii=False),
                    tool_call_id=tool_call_id,
                    name=tool_name,
                )
                consecutive = int(graph_state.get("consecutive_tool_errors") or 0) + 1
                out_err = {
                    "messages": [err_msg],
                    "step_count": step_count,
                    "consecutive_tool_errors": consecutive,
                }
                if consecutive >= 3:
                    out_err["turn_status"] = "failed"
                    out_err["final_response"] = f"连续工具调用失败，本回合已回滚：{conflict_err}"
                return out_err
            cur_flow = dict(graph_state.get("combat_flow") or {})
            if cur_flow.get("combat") and not (state.encounter and state.encounter.active):
                reject_msg = ToolMessage(
                    content=json.dumps({"ok": False, "error": "当前回合已完成战斗收尾，不能再用 report_rule_conflict 回滚已完成的战果，请直接输出最终叙事。"}, ensure_ascii=False),
                    tool_call_id=tool_call_id,
                    name=tool_name,
                )
                return {"messages": [reject_msg], "step_count": step_count}
            conflict_msg = str((validated_conflict or {}).get("message") or "该行动与当前 D&D 2024 规则存在冲突，请调整后再试。").strip()
            return {
                "turn_status": "rules_feedback",
                "narrative_mode": "rules_feedback",
                "rule_conflict_message": conflict_msg,
                "final_response": conflict_msg,
                "step_count": step_count,
            }

        # 3. Standard deterministic tool execution (supports 1-N batch-safe tools or 1 roll/state tool)
        replay_draws = list(graph_state.get("pending_dice_replay") or [])
        tool_results = list(graph_state.get("tool_results") or [])
        timeline_events = list(graph_state.get("timeline_events") or [])
        state_delta = dict(graph_state.get("state_delta") or {})
        combat_flow = dict(graph_state.get("combat_flow") or initial_flow(state))
        consecutive_errors = int(graph_state.get("consecutive_tool_errors") or 0)
        tool_messages: List[ToolMessage] = []
        last_error_text = ""
        batch_changed_state = False
        batch_had_success = False
        batch_had_error = False
        batch_prep_failed = False
        batch_tactical_pause_reason = ""
        batch_needs_dm_spell_followup = False
        batch_nat20_death_revival = False
        initially_active_combatant_ids = {
            cid
            for cid, cmb in ((state.encounter.combatants if (state.encounter and state.encounter.active) else {}).items())
            if cmb.hp_current > 0 and cmb.defeat_state == "active"
        }

        with decision_context(graph_decision), replay_pending_rolls(replay_draws):
            for idx, call_item in enumerate(pending_calls):
                cur_name = str(call_item.get("name") or "")
                cur_args = dict(call_item.get("args") or {})
                cur_id = str(call_item.get("id") or f"call-{uuid4().hex[:8]}")

                if idx > 0 and (batch_had_error or batch_prep_failed):
                    skip_payload: Dict[str, Any] = {
                        "ok": False,
                        "skipped": True,
                        "error": f"同批前置工具执行失败（{last_error_text}），已跳过本次调用，请修正前置工具后一并重试。",
                    }
                    in_active_combat = bool(combat_flow.get("combat") or (state.encounter and state.encounter.active))
                    if idx == len(pending_calls) - 1 and (batch_changed_state or in_active_combat):
                        live_sync = GameLogic(state).get_live_tactical_delta()
                        if in_active_combat:
                            live_sync += "\n" + combat_guidance(state, combat_flow, graph_state.get("initial_game_state"), compact=True)
                        skip_payload["live_state"] = live_sync
                    tool_messages.append(
                        ToolMessage(
                            content=json.dumps(skip_payload, ensure_ascii=False, separators=(",", ":"), default=str),
                            tool_call_id=cur_id,
                            name=cur_name,
                        )
                    )
                    continue

                if idx > 0 and not batch_tactical_pause_reason and state.encounter and state.encounter.active:
                    logic_guard = GameLogic(state)
                    if cur_name == "attack_target":
                        t_ref = str(cur_args.get("target_ref") or "").strip()
                        t_cmb = logic_guard.get_combatant(t_ref) if t_ref else None
                        if t_cmb is not None and (t_cmb.hp_current <= 0 or t_cmb.defeat_state != "active"):
                            batch_tactical_pause_reason = (
                                f"目标 {t_cmb.name} 已被前一击击败倒下，未消耗本次攻击；可改攻其他存活敌人或调用 advance_turn。"
                            )
                    elif cur_name == "roll_saving_throw" and (
                        cur_args.get("damage_expression") or cur_args.get("fail_conditions")
                    ):
                        t_ref = str(cur_args.get("target_ref") or "").strip()
                        t_cmb = logic_guard.get_combatant(t_ref) if t_ref else None
                        if (
                            t_cmb is not None
                            and t_cmb.combatant_id in initially_active_combatant_ids
                            and (t_cmb.hp_current <= 0 or t_cmb.defeat_state != "active")
                        ):
                            batch_tactical_pause_reason = (
                                f"目标 {t_cmb.name} 已被同回合前一击击败倒下，已暂停后续豁免伤害/状态结算；可改对其他目标行动或调用 advance_turn。"
                            )
                    elif cur_name == "end_encounter":
                        has_living_enemy = any(
                            c.side == "enemy" and c.defeat_state == "active" and c.hp_current > 0
                            for c in state.encounter.combatants.values()
                        )
                        if has_living_enemy:
                            batch_tactical_pause_reason = (
                                "场上仍有存活敌方单位，已暂停同批 end_encounter；请继续按先攻结算战斗。"
                            )
                    elif cur_name == "advance_turn":
                        has_living_enemy = any(
                            c.side == "enemy" and c.defeat_state == "active" and c.hp_current > 0
                            for c in state.encounter.combatants.values()
                        )
                        has_living_friendly = any(
                            c.side in {"party", "ally"} and logic_guard._combatant_can_take_turn(c)
                            for c in state.encounter.combatants.values()
                        )
                        if not has_living_enemy:
                            batch_tactical_pause_reason = "场上敌方单位已全部被击败，已停在 advance_turn 前；请确认是否直接调用 end_encounter 收尾战斗。"
                        elif not has_living_friendly:
                            batch_tactical_pause_reason = "己方与在场盟友均已失去行动能力，已停在 advance_turn 前；请确认战局收尾或后续裁定。"
                        elif state.pending_spell_attacks:
                            batch_tactical_pause_reason = "存在待结算的法术攻击（cast_id），请先调用 attack_target 结算后再推进回合。"
                        elif batch_needs_dm_spell_followup:
                            batch_tactical_pause_reason = "本回合刚施放需 DM 后续裁定效果的法术，请先确认是否补充状态/伤害工具后再调用 advance_turn。"
                        elif batch_nat20_death_revival:
                            batch_tactical_pause_reason = "角色死亡豁免掷出自然 20 已恢复 1 HP 清醒，本回合可正常行动，已停在 advance_turn 前。"

                if idx > 0 and batch_tactical_pause_reason:
                    pause_payload: Dict[str, Any] = {
                        "ok": True,
                        "skipped": True,
                        "notice": batch_tactical_pause_reason,
                    }
                    in_active_combat = bool(combat_flow.get("combat") or (state.encounter and state.encounter.active))
                    if idx == len(pending_calls) - 1 and (batch_changed_state or in_active_combat):
                        live_sync = GameLogic(state).get_live_tactical_delta()
                        if in_active_combat:
                            live_sync += "\n" + combat_guidance(state, combat_flow, graph_state.get("initial_game_state"), compact=True)
                        pause_payload["live_state"] = live_sync
                    tool_messages.append(
                        ToolMessage(
                            content=json.dumps(pause_payload, ensure_ascii=False, separators=(",", ":"), default=str),
                            tool_call_id=cur_id,
                            name=cur_name,
                        )
                    )
                    continue

                before_state = state.model_copy(deep=True)
                cur_allowed = self._allowed_tools_for_state(state) if idx > 0 else allowed
                execution = self._execute_single_tool(state, cur_name, cur_args, cur_allowed)

                if execution.ok:
                    batch_had_success = True
                    if execution.state_patch or before_state != state:
                        batch_changed_state = True
                    if cur_name == "cast_spell" and isinstance(execution.payload, dict):
                        if execution.payload.get("effect_resolution") == "dm_adjudicated":
                            batch_needs_dm_spell_followup = True
                    elif cur_name == "roll_death_save" and isinstance(execution.payload, dict):
                        if execution.payload.get("outcome") == "critical_recovery":
                            batch_nat20_death_revival = True
                    combat_flow = update_combat_flow(before_state, state, combat_flow, cur_name)
                    if execution.tool_result is not None:
                        tr_dict = execution.tool_result.model_dump(mode="json")
                        tool_results.append(tr_dict)
                        if tr_dict.get("payload", {}).get("visibility") != "hidden":
                            emit_turn_stream_event(
                                "tool.completed",
                                {
                                    "tool_name": tr_dict["tool_name"],
                                    "status": tr_dict["status"],
                                    "summary": tr_dict["summary"],
                                    "payload": tr_dict.get("payload", {}),
                                },
                            )
                    if execution.timeline_event is not None:
                        timeline_events.append(execution.timeline_event.model_dump(mode="json"))
                    state_delta = reconcile_state_delta(
                        state_delta,
                        before_state,
                        state,
                        execution.state_patch,
                    )
                    payload_out: Dict[str, Any] = {"ok": True}
                    if execution.payload:
                        if cur_name == "lookup_rules" and isinstance(execution.payload.get("snippets"), list):
                            payload_out.update({
                                k: v for k, v in execution.payload.items() if k != "snippets"
                            })
                            payload_out["snippets"] = [
                                {
                                    "source": s.get("source", ""),
                                    "heading": s.get("heading", ""),
                                    "content": str(s.get("content") or "").strip()[:700],
                                }
                                for s in execution.payload["snippets"]
                                if isinstance(s, dict)
                            ]
                        elif cur_name == "attack_target":
                            drop_echo = {
                                "requested_attack_bonus",
                                "requested_damage_expression",
                                "modifier_source",
                                "damage_type_display",
                                "target_defeat_state_display",
                            }
                            payload_out.update({k: v for k, v in execution.payload.items() if k not in drop_echo})
                        else:
                            payload_out.update(execution.payload)
                    if execution.tool_result is not None:
                        payload_out["summary"] = execution.tool_result.summary
                else:
                    # 工具执行失败时原子回滚 before_state，彻底杜绝部分原地修改残留脏状态
                    state = before_state
                    batch_had_error = True
                    if cur_name in PRE_CHECK_PREP_TOOLS:
                        batch_prep_failed = True
                    last_error_text = execution.error or "工具执行失败"
                    payload_out = {"ok": False, "error": last_error_text}
                    if execution.payload:
                        payload_out["detail"] = execution.payload

                in_active_combat = bool(combat_flow.get("combat") or (state.encounter and state.encounter.active))
                if idx == len(pending_calls) - 1 and (batch_changed_state or in_active_combat):
                    live_sync = GameLogic(state).get_live_tactical_delta()
                    if in_active_combat:
                        live_sync += "\n" + combat_guidance(state, combat_flow, graph_state.get("initial_game_state"), compact=True)
                    payload_out["live_state"] = live_sync

                tool_messages.append(
                    ToolMessage(
                        content=json.dumps(payload_out, ensure_ascii=False, separators=(",", ":"), default=str),
                        tool_call_id=cur_id,
                        name=cur_name,
                    )
                )
                trace = NodeTrace(
                    node_name="execute_tool",
                    status="completed" if execution.ok else "error",
                    summary=f"{cur_name} -> {'成功' if execution.ok else (execution.error or '')[:80]}",
                    metadata={"tool_name": cur_name, "ok": execution.ok},
                ).model_dump(mode="json")
                node_traces.append(trace)
                emit_turn_stream_event("turn.node", {"node_name": "execute_tool", "status": trace["status"], "metadata": trace["metadata"]})

        if batch_had_error and not batch_had_success:
            consecutive_errors += 1
        elif batch_had_success and not batch_had_error:
            consecutive_errors = 0

        out: Dict[str, Any] = {
            "game_state": state.model_dump(mode="json"),
            "combat_flow": combat_flow,
            "tool_results": tool_results,
            "timeline_events": timeline_events,
            "state_delta": state_delta,
            "messages": tool_messages,
            "node_traces": node_traces,
            "step_count": step_count,
            "consecutive_tool_errors": consecutive_errors,
            "pending_dice_replay": [],
        }
        if consecutive_errors >= 3:
            out["turn_status"] = "failed"
            out["final_response"] = f"连续工具调用失败，本回合已回滚：{last_error_text}"
        return out

    def _route_after_execute_tool(self, graph_state: DMTurnState) -> str:
        if graph_state.get("turn_status") in {"cancelled", "rule_conflict", "rules_feedback", "failed"}:
            return "commit_turn"
        return "dm_step"

    def _node_check_mechanics(self, graph_state: DMTurnState) -> Dict[str, Any]:
        node_traces = list(graph_state.get("node_traces") or [])
        if graph_state.get("turn_status") in {"cancelled", "rule_conflict", "rules_feedback", "failed"}:
            return {"node_traces": node_traces}

        state = GameState.model_validate(graph_state["game_state"])
        logic = GameLogic(state)
        for char in state.characters.values():
            logic._sync_combatant_from_character(char)

        # Pure mechanical check: if DM-controlled combatant still holds the active turn, nudge DM once or twice
        nudges = int(graph_state.get("enemy_turn_nudges") or 0)
        if self._dm_controlled_turn_pending(graph_state):
            if int(graph_state.get("step_count") or 0) >= MAX_TOOL_STEPS:
                return {
                    "turn_status": "failed",
                    "final_response": "本回合战斗轮次步骤超出上限，已中止并保留回合前状态，请重试。",
                    "node_traces": node_traces,
                }
            if nudges < 2:
                current = state.encounter.get_current_combatant() if state.encounter else None
                actor_name = current.name if current else "敌方单位"
                trace = NodeTrace(
                    node_name="check_mechanics",
                    status="noted",
                    summary=f"等待结算 DM 控制单位 {actor_name} 的回合",
                    metadata={"action": "nudge_dm_turn", "actor": actor_name},
                ).model_dump(mode="json")
                node_traces.append(trace)
                return {
                    "game_state": state.model_dump(mode="json"),
                    "enemy_turn_nudges": nudges + 1,
                    "messages": [
                        HumanMessage(
                            content=f"[系统提示] 当前先攻仍停留在由 DM 控制的 {actor_name}。请先用工具结算其动作并调用 advance_turn 推进到下一位玩家控制角色，再输出最终叙事。"
                        )
                    ],
                    "node_traces": node_traces,
                }

        # Step-cap narration recovery: if step_count hit MAX_TOOL_STEPS while attempting a non-essential tool call,
        # pair unexecuted tool_calls with synthetic ToolMessages and perform one final tool-free narration pass.
        messages = list(graph_state.get("messages") or [])
        last_msg = messages[-1] if messages else None
        unexecuted_calls = list(getattr(last_msg, "tool_calls", None) or []) if isinstance(last_msg, AIMessage) else []
        if (
            unexecuted_calls
            and not str(graph_state.get("final_response") or "").strip()
            and not graph_state.get("narration_cap_nudge_sent")
        ):
            cap_messages: List[BaseMessage] = [
                ToolMessage(
                    content=json.dumps(
                        {"ok": False, "error": "本回合工具步数已达上限，该附加调用未执行；请基于已结算事实直接生成最终叙事。"},
                        ensure_ascii=False,
                    ),
                    tool_call_id=str(tc.get("id") or f"cap-{idx}"),
                    name=str(tc.get("name") or "tool"),
                )
                for idx, tc in enumerate(unexecuted_calls)
            ]
            cap_messages.append(
                HumanMessage(
                    content="[系统提示] 本回合工具调用步数已达上限。请不要再调用任何工具，直接依据上方已结算事实输出面向玩家的完整中文叙事。"
                )
            )
            trace = NodeTrace(
                node_name="check_mechanics",
                status="noted",
                summary="工具步数触顶，切入无工具最终叙事收尾",
                metadata={"action": "nudge_final_narration", "dropped_tool_calls": len(unexecuted_calls)},
            ).model_dump(mode="json")
            node_traces.append(trace)
            return {
                "game_state": state.model_dump(mode="json"),
                "narration_cap_nudge_sent": True,
                "messages": cap_messages,
                "node_traces": node_traces,
            }

        trace = NodeTrace(
            node_name="check_mechanics",
            status="completed",
            summary="规则状态同步完成",
            metadata={"phase": ToolCatalog.effective_phase(state)},
        ).model_dump(mode="json")
        node_traces.append(trace)
        emit_turn_stream_event("turn.node", {"node_name": "check_mechanics", "status": "completed", "metadata": trace["metadata"]})
        return {
            "game_state": state.model_dump(mode="json"),
            "node_traces": node_traces,
        }

    def _route_after_check_mechanics(self, graph_state: DMTurnState) -> str:
        messages = graph_state.get("messages") or []
        if graph_state.get("turn_status") == "completed" and messages and isinstance(messages[-1], HumanMessage) and str(messages[-1].content).startswith("[系统提示]"):
            return "dm_step"
        return "commit_turn"

    def _node_commit_turn(self, graph_state: DMTurnState) -> Dict[str, Any]:
        return self._finalize_turn(dict(graph_state))

    @staticmethod
    def _ensure_feature_annotations(response_text: str, tool_results: List[Dict[str, Any]]) -> str:
        """当本回合调用了公开的 use_feature 或 cast_spell（含搭配的 adjust_hp 治疗/生命结算）而模型漏写行内标记时，自动补入对应段落。"""
        if not response_text or not tool_results:
            return response_text
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", response_text) if part.strip()]
        if not paragraphs:
            return response_text

        idx = 0
        total = len(tool_results)
        while idx < total:
            tr = tool_results[idx] or {}
            tname = tr.get("tool_name")
            if tname == "feature.use" and tr.get("status", "success") == "success":
                payload = tr.get("payload") or {}
                if str(payload.get("visibility") or "public").lower() != "hidden":
                    actor_name = str(payload.get("actor_name") or "").strip()
                    feat_name = str(payload.get("feature_name_display") or payload.get("feature_name") or "").strip()
                    raw_summary = str(tr.get("summary") or "").split(" | ")[0].strip()
                    hp_suffix = ""
                    if idx + 1 < total:
                        nxt = tool_results[idx + 1] or {}
                        if nxt.get("tool_name") == "target.adjust_hp" and nxt.get("status", "success") == "success":
                            hp_core = str(nxt.get("summary") or "").split(" | ")[0].strip()
                            if hp_core:
                                hp_suffix = f" -> {hp_core}"
                                idx += 1
                    already_tagged = bool(
                        feat_name
                        and re.search(
                            rf"\*\*(?:特性|战斗)｜[^\n*]*{re.escape(feat_name)}[^\n*]*\*\*",
                            "\n\n".join(paragraphs),
                        )
                    )
                    if raw_summary and not already_tagged:
                        marker = f"**特性｜{raw_summary}{hp_suffix}**"
                        target_p = next(
                            (
                                p_i
                                for p_i, p_text in enumerate(paragraphs)
                                if (actor_name and actor_name in p_text) and (not feat_name or feat_name in p_text)
                            ),
                            None,
                        )
                        if target_p is None and feat_name:
                            target_p = next((p_i for p_i, p_text in enumerate(paragraphs) if feat_name in p_text), None)
                        if target_p is None and actor_name:
                            target_p = next((p_i for p_i, p_text in enumerate(paragraphs) if actor_name in p_text), None)
                        if target_p is None:
                            target_p = len(paragraphs) - 1
                        paragraphs[target_p] = f"{paragraphs[target_p]} {marker}"
            elif tname == "magic.cast_spell" and tr.get("status", "success") == "success":
                payload = tr.get("payload") or {}
                if str(payload.get("visibility") or "public").lower() != "hidden":
                    caster_name = str(payload.get("caster_name") or "").strip()
                    spell_raw = str(payload.get("spell_name") or "").strip()
                    spell_disp = str(payload.get("spell_name_display") or spell_raw).strip()
                    raw_summary = str(tr.get("summary") or "").split(" | ")[0].strip()
                    hp_suffix = ""
                    if payload.get("effect_resolution") == "dm_adjudicated" and idx + 1 < total:
                        nxt = tool_results[idx + 1] or {}
                        if nxt.get("tool_name") == "target.adjust_hp" and nxt.get("status", "success") == "success":
                            hp_core = str(nxt.get("summary") or "").split(" | ")[0].strip()
                            if hp_core:
                                hp_suffix = f" -> {hp_core}"
                                idx += 1
                    joined = "\n\n".join(paragraphs)
                    name_alts = "|".join(re.escape(n) for n in dict.fromkeys([spell_disp, spell_raw]) if n)
                    caster_prefix = rf"[^\n*]*{re.escape(caster_name)}" if caster_name else ""
                    already_tagged = bool(
                        name_alts
                        and re.search(
                            rf"\*\*(?:法术|特性)｜{caster_prefix}[^\n*]*?(?:{name_alts})[^\n*]*\*\*",
                            joined,
                        )
                    )
                    if raw_summary and not already_tagged:
                        marker = f"**法术｜{raw_summary}{hp_suffix}**"
                        target_p = next(
                            (
                                p_i
                                for p_i, p_text in enumerate(paragraphs)
                                if (caster_name and caster_name in p_text)
                                and ((spell_disp and spell_disp in p_text) or (spell_raw and spell_raw in p_text))
                            ),
                            None,
                        )
                        if target_p is None and spell_disp:
                            target_p = next((p_i for p_i, p_text in enumerate(paragraphs) if spell_disp in p_text), None)
                        if target_p is None and caster_name:
                            target_p = next((p_i for p_i, p_text in enumerate(paragraphs) if caster_name in p_text), None)
                        if target_p is None:
                            target_p = len(paragraphs) - 1
                        paragraphs[target_p] = f"{paragraphs[target_p]} {marker}"
            idx += 1
        return "\n\n".join(paragraphs).strip()

    def _finalize_turn(self, graph_state: Dict[str, Any]) -> Dict[str, Any]:
        status = str(graph_state.get("turn_status") or "completed")
        initial = GameState.model_validate(graph_state["initial_game_state"])
        user_input = str(graph_state.get("user_input") or "")
        node_traces = list(graph_state.get("node_traces") or [])

        if status in {"cancelled", "failed"}:
            rolled_back = initial.model_copy(deep=True)
            rolled_back.pending_turn = None
            return {
                "game_state": rolled_back.model_dump(mode="json"),
                "turn_status": "failed" if status in {"cancelled", "failed"} else status,
                "final_response": self.clean_player_response(graph_state.get("final_response") or "本回合未完成，已恢复回合前状态。"),
                "state_delta": {},
                "tool_results": [],
                "timeline_events": [],
                "node_traces": node_traces,
            }

        if status in {"rule_conflict", "rules_feedback"}:
            rolled_back = initial.model_copy(deep=True)
            rolled_back.pending_turn = None
            rf_dict = graph_state.get("rules_feedback") or {}
            reply = self.clean_player_response(
                graph_state.get("rule_conflict_message") or (rf_dict.get("message") if isinstance(rf_dict, dict) else "") or graph_state.get("final_response") or "行动与当前规则冲突，请调整后再试。"
            )
            appended_chat = [
                ChatMessage(role="user", content=user_input, narrative_mode="rules_feedback"),
                ChatMessage(role="assistant", content=reply, narrative_mode="rules_feedback", roll_records_recorded=True),
            ]
            rolled_back.chat_history.extend(appended_chat)
            rolled_back.turn_number += 1
            return {
                "game_state": rolled_back.model_dump(mode="json"),
                "turn_status": "rules_feedback",
                "narrative_mode": "rules_feedback",
                "final_response": reply,
                "state_delta": {},
                "tool_results": [],
                "timeline_events": [],
                "node_traces": node_traces,
            }

        state = GameState.model_validate(graph_state["game_state"])
        if state.pending_spell_attacks:
            rolled_back = initial.model_copy(deep=True)
            rolled_back.pending_turn = None
            return {
                "game_state": rolled_back.model_dump(mode="json"),
                "turn_status": "failed",
                "final_response": "存在尚未结算的法术攻击，本回合已回滚，请重试。",
                "state_delta": {},
                "tool_results": [],
                "timeline_events": [],
                "node_traces": node_traces,
            }
        state.pending_turn = None
        state.turn_number += 1
        response_text = self.clean_player_response(graph_state.get("final_response") or "")
        if not response_text:
            response_text = "局势已按规则结算完毕，请告诉我你接下来的行动。"
        lib = getattr(self.tool_service, "library", None) if self.tool_service else None
        if lib is None:
            from library import Library
            lib = Library()
        response_text = ensure_inventory_annotations(
            response_text,
            inventory_annotations(initial, state, localize=lib.localize_game_terms),
        )
        raw_tool_results = list(graph_state.get("tool_results") or [])
        response_text = self._ensure_feature_annotations(response_text, raw_tool_results)
        missing_saves: List[str] = []
        for tr in raw_tool_results:
            for ev in ((tr.get("payload") or {}).get("effect_events") or []):
                if ev.get("type") in {"spell_save", "death_save"} and ev.get("summary"):
                    marker = f"*骰点｜{ev['summary']}*"
                    if ev["summary"] not in response_text and marker not in missing_saves:
                        missing_saves.append(marker)
        if missing_saves:
            response_text = response_text + "\n\n" + "\n".join(missing_saves)

        combat_flow = graph_state.get("combat_flow") or {}
        in_combat = bool((state.encounter and state.encounter.active) or combat_flow.get("combat"))
        narrative_mode = str(graph_state.get("narrative_mode") or ("combat" if in_combat else "story"))

        user_msg = ChatMessage(role="user", content=user_input, narrative_mode=narrative_mode)
        assistant_msg = ChatMessage(
            role="assistant",
            content=response_text,
            narrative_mode=narrative_mode,
            roll_records_recorded=True,
        )
        state.chat_history.extend([user_msg, assistant_msg])

        timeline_events = [
            SessionEvent.model_validate(ev) for ev in (graph_state.get("timeline_events") or [])
        ]
        player_event = SessionEvent(type="player_action", summary="Player action", content=user_input)
        dm_event = SessionEvent(
            type="assistant_response",
            summary="DM response",
            content=response_text,
            payload={"turn_status": "completed", "narrative_mode": narrative_mode},
        )
        all_new_events = [player_event, *timeline_events, dm_event]
        state.timeline.extend(all_new_events)

        tool_results = [
            ToolResult.model_validate(item) for item in (graph_state.get("tool_results") or [])
        ]
        state.latest_tool_results = tool_results

        commit_trace = NodeTrace(
            node_name="commit_turn",
            status="completed",
            summary=f"回合 #{state.turn_number} 已提交",
            metadata={"narrative_mode": narrative_mode, "tool_results_count": len(tool_results)},
        ).model_dump(mode="json")
        node_traces.append(commit_trace)
        emit_turn_stream_event("turn.node", {"node_name": "commit_turn", "status": "completed", "metadata": commit_trace["metadata"]})

        turn_trace = TurnTrace(
            turn_number=state.turn_number,
            turn_status="completed",
            mode=str(graph_state.get("mode") or "start"),
            thread_id=str(graph_state.get("thread_id") or ""),
            phase=ToolCatalog.effective_phase(state),
            scene=state.scene,
            tool_round_limit=MAX_TOOL_STEPS,
            user_input=user_input,
            response=response_text,
            allowed_tools=list(graph_state.get("allowed_tools") or []),
            tool_results=tool_results,
            rag_metadata=dict(graph_state.get("rag_metadata") or {}),
            state_delta=dict(graph_state.get("state_delta") or {}),
            node_traces=[NodeTrace.model_validate(nt) for nt in node_traces],
        )
        state.turn_traces.append(turn_trace)
        if len(state.turn_traces) > 30:
            state.turn_traces = state.turn_traces[-30:]

        return {
            "game_state": state.model_dump(mode="json"),
            "turn_status": "completed",
            "narrative_mode": narrative_mode,
            "final_response": response_text,
            "tool_results": [item.model_dump(mode="json") for item in tool_results],
            "timeline_events": [ev.model_dump(mode="json") for ev in all_new_events],
            "state_delta": dict(graph_state.get("state_delta") or {}),
            "node_traces": node_traces,
        }

    def _build_graph(self) -> Any:
        builder = StateGraph(DMTurnState)
        builder.add_node("prepare_turn", self._node_prepare_turn)
        builder.add_node("dm_step", self._node_dm_step)
        builder.add_node("execute_tool", self._node_execute_tool)
        builder.add_node("check_mechanics", self._node_check_mechanics)
        builder.add_node("commit_turn", self._node_commit_turn)

        builder.add_edge(START, "prepare_turn")
        builder.add_edge("prepare_turn", "dm_step")
        builder.add_conditional_edges("dm_step", self._route_after_dm_step, {"execute_tool": "execute_tool", "check_mechanics": "check_mechanics"})
        builder.add_conditional_edges("execute_tool", self._route_after_execute_tool, {"dm_step": "dm_step", "commit_turn": "commit_turn"})
        builder.add_conditional_edges("check_mechanics", self._route_after_check_mechanics, {"dm_step": "dm_step", "commit_turn": "commit_turn"})
        builder.add_edge("commit_turn", END)
        return builder.compile(checkpointer=self._checkpointer)

    # -----------------------------------------------------------------------
    # Public Turn Lifecycle (run_turn / resume_turn / generate_adventure_hook)
    # -----------------------------------------------------------------------

    def _package_result(
        self,
        initial_state: GameState,
        graph_output: Dict[str, Any],
        thread_id: str,
        mode: str,
        user_input: str,
        captured_rolls: List[RollRecord],
        usage_capture: Optional[TokenUsageCapture] = None,
    ) -> TurnResult:
        turn_usage = usage_capture.summary if usage_capture is not None else TokenUsageSummary()
        turn_delta_usage = usage_capture.delta if usage_capture is not None else TokenUsageSummary()

        # Check for LangGraph interrupt payload
        interrupts = graph_output.get("__interrupt__")
        if interrupts:
            first = interrupts[0]
            payload = getattr(first, "value", first) if not isinstance(first, dict) else first
            if not isinstance(payload, dict):
                payload = {"kind": "player_choice", "prompt": str(payload), "details": {}}
            details = dict(payload.get("details") or {})
            details["state_fingerprint"] = self._state_fingerprint(initial_state)
            pending = PendingTurnState(
                thread_id=thread_id,
                kind=str(payload.get("kind") or "player_choice"),
                phase=str(payload.get("phase") or ToolCatalog.effective_phase(initial_state)),
                prompt=str(payload.get("prompt") or "请做出你的选择。"),
                original_input=user_input,
                details=details,
                roll_records=settle_rolls(captured_rolls, "pending"),
                token_usage=turn_usage if turn_usage.llm_calls > 0 else None,
            )
            paused_state = initial_state.model_copy(deep=True)
            if turn_delta_usage.llm_calls > 0:
                paused_state.token_usage = merge_token_usage(initial_state.token_usage, turn_delta_usage)
                paused_state.last_turn_token_usage = turn_usage
            paused_state.pending_turn = pending
            return TurnResult(
                response=pending.prompt,
                roll_records=list(pending.roll_records),
                token_usage=turn_usage if turn_usage.llm_calls > 0 else None,
                turn_status="input_required",
                pending_input=pending.to_client_payload(),
                history=list(paused_state.chat_history),
                history_append=[],
                timeline=list(paused_state.timeline),
                timeline_append=[],
                tool_results=[],
                state_delta={},
                game_state=paused_state,
            )

        status = str(graph_output.get("turn_status") or "completed")
        final_state = GameState.model_validate(graph_output["game_state"])
        settled_rolls = settle_rolls(captured_rolls, "committed" if status == "completed" else "rolled_back")

        prep_usage_raw = graph_output.get("world_prep_token_usage")
        prep_usage = (
            TokenUsageSummary.model_validate(prep_usage_raw)
            if status == "completed" and isinstance(prep_usage_raw, dict) and prep_usage_raw
            else None
        )
        comp_usage_raw = graph_output.get("compaction_token_usage")
        comp_usage = (
            TokenUsageSummary.model_validate(comp_usage_raw)
            if status == "completed" and isinstance(comp_usage_raw, dict) and comp_usage_raw
            else None
        )
        cumulative_usage = initial_state.token_usage
        if prep_usage is not None and prep_usage.llm_calls > 0:
            cumulative_usage = merge_token_usage(cumulative_usage, prep_usage)
        if comp_usage is not None and comp_usage.llm_calls > 0:
            cumulative_usage = merge_token_usage(cumulative_usage, comp_usage)
        if turn_delta_usage.llm_calls > 0:
            cumulative_usage = merge_token_usage(cumulative_usage, turn_delta_usage)
        final_state.token_usage = cumulative_usage
        if turn_usage.llm_calls > 0:
            final_state.last_turn_token_usage = turn_usage

        if status == "completed":
            ctx_policy = resolve_context_window_policy(self.model_provider, self.model_name)
            comp_obj = final_state.campaign.compaction
            comp_obj.context_window_tokens = ctx_policy.context_window_tokens
            comp_obj.auto_compact_token_limit = ctx_policy.auto_compact_token_limit
            if usage_capture is not None and usage_capture.last_call_context_tokens > 0:
                comp_obj.last_context_tokens = int(usage_capture.last_call_context_tokens)
            else:
                comp_obj.last_context_tokens = effective_context_tokens(final_state)
            comp_obj.last_context_turn = int(final_state.turn_number or 0)

        if status in {"completed", "rules_feedback"} and final_state.chat_history and final_state.chat_history[-1].role == "assistant":
            if status == "completed":
                final_state.chat_history[-1].roll_records = settled_rolls
                final_state.chat_history[-1].roll_records_recorded = True
            if turn_usage.llm_calls > 0:
                final_state.chat_history[-1].token_usage = turn_usage

        base_hist_len = len(initial_state.chat_history)
        history_append = list(final_state.chat_history[base_hist_len:]) if status in {"completed", "rules_feedback"} else []
        timeline_append = [
            SessionEvent.model_validate(ev) for ev in (graph_output.get("timeline_events") or [])
        ] if status == "completed" else []
        tool_results = [
            ToolResult.model_validate(tr) for tr in (graph_output.get("tool_results") or [])
        ] if status == "completed" else []
        turn_trace = final_state.turn_traces[-1] if final_state.turn_traces and status == "completed" else None
        if status == "completed" and turn_trace is not None:
            if turn_usage.llm_calls > 0:
                turn_trace.token_usage = turn_usage
            final_state.turn_traces = [*initial_state.turn_traces[-29:], turn_trace]
        elif status != "completed":
            final_state.turn_traces = list(initial_state.turn_traces)

        return TurnResult(
            response=str(graph_output.get("final_response") or ""),
            roll_records=settled_rolls,
            token_usage=turn_usage if turn_usage.llm_calls > 0 else None,
            turn_status=status,
            pending_input={},
            turn_trace=turn_trace,
            history=list(final_state.chat_history),
            history_append=history_append,
            timeline=list(final_state.timeline),
            timeline_append=timeline_append,
            tool_results=tool_results,
            rag_metadata=dict(graph_output.get("rag_metadata") or {}),
            state_delta=dict(graph_output.get("state_delta") or {}) if status == "completed" else {},
            game_state=final_state,
        )

    def run_turn(self, state: GameState, user_input: str) -> TurnResult:
        self._ensure_checkpointer_ready()
        initial = state.model_copy(deep=True)
        thread_id = f"{state.game_id or 'game'}-{uuid4().hex[:12]}"
        config = {"configurable": {"thread_id": thread_id}}
        slim_state = initial.model_dump(mode="json")
        slim_state["turn_traces"] = []
        initial_payload: DMTurnState = {
            "mode": "start",
            "thread_id": thread_id,
            "user_input": str(user_input or ""),
            "initial_game_state": slim_state,
            "game_state": dict(slim_state),
            "messages": [],
            "tool_results": [],
            "timeline_events": [],
            "state_delta": {},
            "node_traces": [],
            "pending_dice_replay": [],
        }
        with capture_rolls() as rolls, capture_token_usage() as usage_capture:
            try:
                output = self._graph.invoke(initial_payload, config=config)
            except GraphInterrupt:
                raise
            except Exception as exc:
                self._delete_checkpoint_thread(thread_id)
                rolled_back = initial.model_copy(deep=True)
                rolled_back.pending_turn = None
                if usage_capture.delta.llm_calls > 0:
                    rolled_back.token_usage = merge_token_usage(initial.token_usage, usage_capture.delta)
                    rolled_back.last_turn_token_usage = usage_capture.summary
                return TurnResult(
                    response=f"本回合执行失败，已保留回合前状态：{exc}",
                    roll_records=settle_rolls(rolls.records, "rolled_back"),
                    token_usage=usage_capture.summary if usage_capture.summary.llm_calls > 0 else None,
                    turn_status="failed",
                    history=list(rolled_back.chat_history),
                    timeline=list(rolled_back.timeline),
                    state_delta={},
                    game_state=rolled_back,
                )
        result = self._package_result(
            initial,
            output,
            thread_id,
            "start",
            user_input,
            list(rolls.records),
            usage_capture=usage_capture,
        )
        if result.turn_status == "completed" and self.world_prep is not None:
            ack = getattr(self.world_prep, "acknowledge", None)
            plan_id = str(output.get("world_prep_plan_id") or "")
            if callable(ack) and plan_id:
                ack(state.game_id, plan_id)
        if result.turn_status == "completed" and self.compaction_queue is not None:
            comp_task_id = str(output.get("compaction_task_id") or "")
            if comp_task_id:
                self.compaction_queue.acknowledge(state.game_id, comp_task_id)
        if result.turn_status != "input_required":
            self._delete_checkpoint_thread(thread_id, turn_number=result.game_state.turn_number)
        return result

    def resume_turn(self, state: GameState, user_input: str) -> TurnResult:
        self._ensure_checkpointer_ready()
        initial = state.model_copy(deep=True)
        pending = initial.pending_turn
        if not pending:
            return self.run_turn(state, user_input)

        # Drift guard: if saved state changed while paused, abort checkpoint and preserve saved state
        expected_fp = str(pending.details.get("state_fingerprint") or "")
        if expected_fp and expected_fp != self._state_fingerprint(initial):
            self._delete_checkpoint_thread(pending.thread_id)
            cleaned = initial.model_copy(deep=True)
            cleaned.pending_turn = None
            return TurnResult(
                response="暂停的回合因存档版本已变化而中止；已保存的物品和进度保留。",
                turn_status="failed",
                history=list(cleaned.chat_history),
                timeline=list(cleaned.timeline),
                state_delta={},
                game_state=cleaned,
            )

        # Direct cancel before touching checkpoint if allow_cancel is enabled
        answer = str(user_input or "").strip()
        if pending.details.get("allow_cancel", True) and answer.casefold() in CANCEL_INPUTS:
            self._delete_checkpoint_thread(pending.thread_id)
            cleaned = initial.model_copy(deep=True)
            cleaned.pending_turn = None
            return TurnResult(
                response="已取消本次抉择，已保留回合前状态。",
                turn_status="failed",
                history=list(cleaned.chat_history),
                timeline=list(cleaned.timeline),
                state_delta={},
                game_state=cleaned,
            )

        thread_id = pending.thread_id
        config = {"configurable": {"thread_id": thread_id}}
        prior_rolls = list(pending.roll_records or [])
        replay_draws = list(pending.details.get("_dice_replay") or [])
        if replay_draws:
            try:
                self._graph.update_state(config, {"pending_dice_replay": replay_draws})
            except Exception:
                pass

        with capture_rolls() as rolls, capture_token_usage(pending.token_usage) as usage_capture:
            try:
                output = self._graph.invoke(Command(resume={"message": answer}), config=config)
            except GraphInterrupt:
                raise
            except Exception as exc:
                self._delete_checkpoint_thread(thread_id)
                rolled_back = initial.model_copy(deep=True)
                rolled_back.pending_turn = None
                if usage_capture.delta.llm_calls > 0:
                    rolled_back.token_usage = merge_token_usage(initial.token_usage, usage_capture.delta)
                    rolled_back.last_turn_token_usage = usage_capture.summary
                return TurnResult(
                    response=f"恢复暂停回合失败，已保留回合前状态：{exc}",
                    roll_records=settle_rolls(prior_rolls + list(rolls.records), "rolled_back"),
                    token_usage=usage_capture.summary if usage_capture.summary.llm_calls > 0 else None,
                    turn_status="failed",
                    history=list(rolled_back.chat_history),
                    timeline=list(rolled_back.timeline),
                    state_delta={},
                    game_state=rolled_back,
                )
        result = self._package_result(
            initial,
            output,
            thread_id,
            "resume",
            pending.original_input or answer,
            prior_rolls + list(rolls.records),
            usage_capture=usage_capture,
        )
        if result.turn_status == "completed" and self.world_prep is not None:
            ack = getattr(self.world_prep, "acknowledge", None)
            plan_id = str(output.get("world_prep_plan_id") or "")
            if callable(ack) and plan_id:
                ack(state.game_id, plan_id)
        if result.turn_status == "completed" and self.compaction_queue is not None:
            comp_task_id = str(output.get("compaction_task_id") or "")
            if comp_task_id:
                self.compaction_queue.acknowledge(state.game_id, comp_task_id)
        if result.turn_status != "input_required":
            self._delete_checkpoint_thread(thread_id, turn_number=result.game_state.turn_number)
        return result

    def generate_improv_adventure(
        self, state: GameState, opening_prompt: str = ""
    ) -> tuple[AdventureHook, Dict[str, Any]]:
        from adventure_service import build_ai_adventure_prompt, parse_generated_adventure_bundle

        clean_prompt = str(opening_prompt or "").strip()
        characters = list(state.characters.values())
        if not self.enable_model and self._model is None:
            party = "、".join(f"{c.name}（{c.class_name} {c.level}级）" for c in characters) or "新组建的冒险小队"
            default_opening = (
                f"{clean_prompt}\n\n夜雨正顺着雾港老码头的石檐滴落，守夜人老巴伦提着风灯迎上前，将半块暗红蜡封残片递到你们手中，远处沉没钟楼在雾中闷响了一声。"
                if clean_prompt
                else "细雨敲打着雾港老石砌码头的木栈桥，潮水刚漫过第三级生满藤壶的石阶。守夜人老巴伦提着昏黄的风灯快步迎上来，把半块沾满海藻与暗红封蜡的羊皮残片塞进你们手里——那是昨夜失踪的渡船人托他转交的求救信。远处防波堤外，那座沉没半截的旧钟楼在无风的夜雾里闷响了一声，码头仓库阴影中随即响起沉重而急促的靴声。"
            )
            hook = AdventureHook(
                adventure_id="adv-ai-mistport-ledger",
                title="雾港黑钟与沉船契约",
                summary=f"为 {party} 量身构思的剑湾海港调查冒险：沉没旧码头的海底古钟在涨潮夜自行鸣响，失踪渡船人留下的蜡封账本牵出商会与水下教团的暗约。",
                tone="剑湾悬疑·海岸调查",
                difficulty="中等",
                opening_scene=default_opening,
                scale="improv",
                scale_label="DM 即兴",
                recommended_levels=f"{min((c.level for c in characters), default=1)} 级",
                estimated_chapters="动态展开",
                setting="剑湾南岸·雾港旧码头",
                tags=["DM 即兴", "海港调查", "沉船暗约"],
            )
            seed = {
                "starting_location": "雾港旧码头·三号栈桥",
                "starting_objectives": [
                    "检查守夜人老巴伦塞来的蜡封残片，辨认失踪渡船人留下的线索",
                    "查明码头仓库阴影中逼近的来客身份，并探寻防波堤外沉没古钟的异常",
                ],
                "world_entries": [
                    {
                        "entry_id": "loc-mistport-pier",
                        "fact": {
                            "kind": "location",
                            "title": "雾港旧码头",
                            "summary": "雾港年久失修的北侧货栈与防波堤，退潮时露出通往沉没旧钟楼地窖的石道。",
                        },
                        "basis": "DM即兴开局",
                        "public_discovery": {
                            "title": "雾港见闻：沉没钟楼的夜鸣",
                            "summary": "近半个月来，每逢大潮夜雾港外海都会传来沉闷钟声，已有两名夜班渡船人失踪。",
                        },
                    },
                    {
                        "entry_id": "npc-barren-watchman",
                        "fact": {
                            "kind": "npc",
                            "title": "老守夜人巴伦",
                            "summary": "在旧码头值守二十年的独眼老水手，手握渡船人托付的半块蜡封契约。",
                            "motive": "保住老友性命并把真相交给敢管闲事的冒险者。",
                            "attitude": "紧张友善",
                            "links": ["loc-mistport-pier"],
                        },
                        "basis": "DM即兴开局",
                    },
                    {
                        "entry_id": "sec-sunken-pact",
                        "fact": {
                            "kind": "secret",
                            "title": "港务商会与深海教团的走私契约",
                            "summary": "港务副总管私下用沉没钟楼地窖向鱼人教团交付祭品以换取航道平安，渡船人无意间撞破交接现场被囚禁在钟楼底层。",
                            "links": ["loc-mistport-pier", "npc-barren-watchman"],
                        },
                        "basis": "DM即兴开局",
                    },
                    {
                        "entry_id": "clk-high-tide-offering",
                        "fact": {
                            "kind": "clock",
                            "title": "午夜大潮献祭",
                            "summary": "深海教团将在午夜满潮时把被俘的渡船人拖入沉没钟楼底层完成血契。",
                            "segments": 4,
                            "trigger": "时钟走满时，渡船人遇害，钟楼周边海域涌出鱼人突袭码头。",
                            "links": ["sec-sunken-pact"],
                        },
                        "basis": "DM即兴开局",
                        "progress": 0,
                    },
                    {
                        "entry_id": "qst-mistport-ferryman",
                        "fact": {
                            "kind": "quest",
                            "title": "寻找失踪渡船人与黑钟真相",
                            "summary": "沿着蜡封残片追查渡船人下落，揭开雾港旧码头的幕后交易。",
                            "status": "open",
                            "links": ["loc-mistport-pier", "npc-barren-watchman"],
                        },
                        "basis": "DM即兴开局",
                        "public_discovery": {
                            "title": "眼前委托：渡船人的求救蜡封",
                            "summary": "失踪渡船人托老巴伦转交了半块暗红蜡封残片，似乎指向旧码头仓库与防波堤外的沉没钟楼。",
                        },
                    },
                ],
            }
            return hook, seed

        model = self._create_model()
        prompt = build_ai_adventure_prompt(
            characters,
            state.campaign.available_adventures,
            opening_prompt=clean_prompt,
        )
        resp = model.invoke([HumanMessage(content=prompt)])
        record_model_usage(resp, prompt_text=prompt, stage="adventure_gen")
        raw = _extract_text(getattr(resp, "content", resp)).strip()
        return parse_generated_adventure_bundle(raw, characters=characters)

    def generate_adventure_hook(self, state: GameState) -> AdventureHook:
        hook, _ = self.generate_improv_adventure(state)
        return hook


# Compatibility alias
DMGraphRunner = DMEngine
