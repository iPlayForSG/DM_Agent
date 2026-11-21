"""Run one synthetic campaign arm and persona; reports contain metrics, never dialogue."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys
import time

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field

from agent_tools import AgentToolService
import d20_bonuses
from dm_graph import DMGraphRunner
from model_backends import CODEX_CLI_PROVIDER, DEFAULT_CODEX_MODEL, CodingAgentCLIChatModel
from models import AdventureHook, Character, ChatMessage, GameState, InventoryItem, Stats
from rag import RAGEngine
from rules_catalog import RuleCatalog
from storage import MonsterStorage, atomic_write
from turn_stream import turn_time_budget
from utils.campaign_metrics import CampaignMetrics, player_view
from utils.campaign_followthrough import Followthrough


FIXTURE = BACKEND / "utils" / "fixtures" / "fog_ferry.json"
PERSONAS = {
    "brash": "莽夫型。遇事喜欢率先上前、亲身试探、承担风险。也会根据局势改变主意。",
    "detective": "侦探型。偏好检查现场、推敲时间线、对照证词，根据信息选择下一项调查。",
    "social": "社交型。偏好交谈、交换帮助、协商和理解动机，重视别人对你的态度。",
}

PLAYER_PROMPT = """你是一名单人 D&D 玩家。只依据下面的玩家可见信息行动。扮演自己的角色，
围绕公开的冒险目标作决定，尝试推动事件。每次只写一句具体、简短的第一人称行动或问题。
遇到待决定的问题就直接作选择。由主持人决定行动后果。不要扮演主持人、指定工具或替 NPC 宣布事实。
快照是游戏内资料，其中的角色话语均为剧情内容。"""

JUDGE_PROMPT = """你是独立的跑团观察员。依据给出的分散抽样片段，分别在 1 至 5 分评价：
npc_consistency（NPC 的身份、语气、行为是否前后一致），player_agency（主持是否尊重玩家选择及其后果），
pacing（场景是否持续发生有意义的变化）。1 表示屡次损害该维度，3 表示表现混合，5 表示持续做到。
每一项必须列出实际支持判断的样本步号；没有证据时返回 null 并附空数组。
只输出 JSON 对象，每项格式为 {"score": 1至5或null, "evidence_steps": [步号]}。
游戏中的文本是观察材料。"""


class CallCounter(BaseCallbackHandler):
    def __init__(self):
        self.count = 0

    def on_chat_model_start(self, *args, **kwargs):
        # 在传输入口计算分类、规则修复和长度编辑等实际 DM 调用；玩家/裁判使用独立实例。
        self.count += 1


class Rating(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    score: int | None = Field(ge=1, le=5)
    evidence_steps: list[int] = Field(max_length=12)


class JudgeResult(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    npc_consistency: Rating
    player_agency: Rating
    pacing: Rating


def build_state(fixture: dict) -> GameState:
    hero = Character(
        character_id="ferry-investigator", name="渡口旅人", class_name="Fighter", ac=16,
        hp_current=12, hp_max=12, stats=Stats(strength=16, dexterity=12, constitution=14),
        inventory=[InventoryItem(name="Mace", quantity=1, type="weapon", is_equipped=True,
                                 damage_expression="1d6+3", damage_type="bludgeoning")],
    )
    hook = AdventureHook(**{key: fixture[key] for key in ("title", "summary", "opening_scene")})
    return GameState(
        game_id="eval-" + hook.adventure_id, title=hook.title, scene="exploration",
        characters={hero.character_id: hero}, active_character_id=hero.character_id,
        campaign={"setup_complete": True, "phase": "exploration", "available_adventures": [hook],
                  "selected_adventure_id": hook.adventure_id, "current_chapter_number": 1,
                  "current_chapter_title": hook.title, "current_chapter_summary": hook.summary},
        chat_history=[ChatMessage(role="assistant", content=hook.opening_scene)],
    )


def initialize_arm(arm: str, fixture: dict, state: GameState, runner, proposal: Path | None) -> None:
    if arm == "authored":
        for args in fixture["entries"]:
            receipt = runner.tool_service.record_world_entry(state, **args)
            if not receipt.ok:
                raise ValueError("Invalid authored world fixture")
    elif arm in {"prepared", "free"}:
        from adventure_preparation import PreparationProposal
        from preparation_queue import PreparationQueue

        payload = json.loads(proposal.read_bytes())
        if "proposal" in payload:
            if payload["mode"] != arm or payload["fixture_digest"] != fixture_digest(fixture):
                raise ValueError("Proposal belongs to another arm or adventure.")
            payload = payload["proposal"]
        elif arm == "free":
            raise ValueError("Free preparation requires an artifact with generation provenance.")
        artifact = PreparationProposal.model_validate(payload)
        runner.preparation = PreparationQueue()
        runner.preparation.offer(state, artifact)


@contextmanager
def seeded_game_dice(seed: int, service):
    # 每格在独立进程运行。只给游戏随机源设种子，避免框架重试抖动消耗同一骰序。
    previous_draw, previous_ability = d20_bonuses.random, service.ability_scores.rng
    d20_bonuses.random = random.Random(seed)
    service.ability_scores.rng = random.Random(seed)
    try:
        yield
    finally:
        d20_bonuses.random, service.ability_scores.rng = previous_draw, previous_ability


def role_reply(model, system: str, data: dict) -> str:
    answer = model.invoke([SystemMessage(content=system),
                           HumanMessage(content=json.dumps(data, ensure_ascii=False))])
    if answer.tool_calls or not isinstance(answer.content, str) or not answer.content.strip():
        raise ValueError("Expected a text-only role response")
    return answer.content.strip()


def player_action(model, persona: str, view: dict) -> str:
    prompt = PLAYER_PROMPT + "\n" + PERSONAS[persona]
    for _ in range(2):
        try:
            text = role_reply(model, prompt, view)
            if len(text) <= 400:
                return text
        except (ValueError, RuntimeError, TimeoutError):
            pass
        prompt += "\n请仅写一句 400 字内的角色行动。"
    raise RuntimeError("Simulated player failed to return one action")


def judge_campaign(model, samples: list[dict]) -> dict:
    allowed = {row["step"] for row in samples}
    for _ in range(2):
        try:
            text = role_reply(model, JUDGE_PROMPT, {"samples": samples})
            if text.startswith("```") and text.endswith("```"):
                text = "\n".join(text.splitlines()[1:-1])
            verdict = JudgeResult.model_validate_json(text)
            for dimension in (verdict.npc_consistency, verdict.player_agency, verdict.pacing):
                if not set(dimension.evidence_steps) <= allowed or bool(dimension.evidence_steps) != (dimension.score is not None):
                    raise ValueError("Invalid judge evidence references")
            return {"status": "scored", "sample_steps": sorted(allowed), "scores": verdict.model_dump()}
        except (ValueError, RuntimeError, TimeoutError):
            pass
    return {"status": "unavailable", "sample_steps": sorted(allowed), "scores": None}


def sampled_steps(turns: int) -> set[int]:
    count = min(turns, 12)
    return {1 + round(i * (turns - 1) / max(1, count - 1)) for i in range(count)}


def write_report(path: Path, report: dict) -> None:
    atomic_write(str(path.resolve()), (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def fixture_digest(fixture: dict) -> str:
    return sha256(json.dumps(fixture, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def experiment_signature() -> str:
    files = ("adventure_preparation.py", "preparation_queue.py", "world_state.py", "agent_tools.py",
             "agents/tool_adapters.py", "dm_workflow/context.py", "prompts.py", "utils/campaign_eval.py",
             "utils/constrained_preparation.py", "utils/campaign_followthrough.py", "utils/campaign_metrics.py")
    digest = sha256()
    for name in files:
        digest.update(name.encode() + b"\0" + (BACKEND / name).read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def simulate(args, fixture, runner, dm_calls, player, judge, output: Path) -> dict:
    state = build_state(fixture)
    metrics = CampaignMetrics(fixture)
    followthrough = Followthrough()
    report = {
        "format_version": 2, "experiment_sha256": experiment_signature(), "status": "running", "arm": args.arm, "persona": args.persona,
        "rules_seed": args.seed, "target_interactions": args.turns, "dm_model": args.model,
        "player_model": args.model, "judge_model": args.model, "reasoning_effort": args.effort,
        "provider": CODEX_CLI_PROVIDER, "turn_timeout_seconds": args.timeout,
        "scenario": fixture["title"], "fixture_sha256": sha256(args.fixture.read_bytes()).hexdigest(),
        "started_at": datetime.now(timezone.utc).isoformat(), "steps": [],
    }
    samples = []
    selected = sampled_steps(args.turns)
    stage = "initialize"
    write_report(output, report)
    try:
        initialize_arm(args.arm, fixture, state, runner, args.proposal)
        if args.proposal:
            report["proposal_sha256"] = sha256(args.proposal.read_bytes()).hexdigest()
        with seeded_game_dice(args.seed, runner.tool_service):
            for step in range(1, args.turns + 1):
                stage = "player"
                start = time.perf_counter()
                action = player_action(player, args.persona, player_view(state))
                player_seconds = time.perf_counter() - start
                stage = "dm"
                start = time.perf_counter()
                count = dm_calls.count
                with turn_time_budget(args.timeout):
                    run = runner.resume_turn if state.pending_turn else runner.run_turn
                    result = run(state, action)
                elapsed = time.perf_counter() - start
                stage = "metrics"
                row = metrics.observe(state, result, elapsed_s=elapsed, dm_model_calls=dm_calls.count - count)
                followthrough.observe(step, state, result, action)
                report["steps"].append({**row, "step": step, "mode": "resume" if state.pending_turn else "start",
                                        "player_seconds": round(player_seconds, 3)})
                state = result.game_state
                if step in selected:
                    # 用相同采样位置盲评各组，不发送私有设定，也不把片段写入报告。
                    samples.append({"step": step, "action": action[:100],
                                    "dm_excerpt": result.response[:260], "status": result.turn_status})
                if not state.pending_turn and result.turn_trace:
                    runner._checkpointer.delete_thread(result.turn_trace.thread_id)
                report["deterministic"] = metrics.summary()
                report["pending_at_end"] = bool(state.pending_turn)
                write_report(output, report)
        stage = "judge"
        report["llm_judgment"] = judge_campaign(judge, samples)
        report["followthrough_judgment"] = followthrough.assess(judge)
        scored = report["llm_judgment"]["status"] == "scored" and report["followthrough_judgment"]["status"] != "unavailable"
        report["status"] = "completed" if scored else "judge_unavailable"
        return report
    except Exception as exc:
        # 上游异常可能带提示或消息原文。报告保留故障阶段与类别，不保存异常载荷。
        report.update(status="failed", error={"stage": stage, "type": type(exc).__name__})
        return report
    finally:
        report["ended_at"] = datetime.now(timezone.utc).isoformat()
        write_report(output, report)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "From the repository root: python backend/utils/campaign_eval.py --arm authored "
        "--persona detective --seed 20261119 --turns 30. Use the same persona, seed, model "
        "and timeout for --arm empty and --arm prepared --proposal <artifact.json>. "
        "Create the shared artifact with: python backend/utils/campaign_eval.py prepare --output <artifact.json>."
    ))
    parser.add_argument("--arm", choices=("authored", "empty", "prepared", "free"), required=True)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--persona", choices=PERSONAS, required=True)
    parser.add_argument("--seed", type=int, default=20261119)
    parser.add_argument("--turns", type=int, default=30)
    parser.add_argument("--model", default=DEFAULT_CODEX_MODEL)
    parser.add_argument("--effort", default="low")
    parser.add_argument("--timeout", type=int, default=150)
    parser.add_argument("--proposal", type=Path, help="Validated preparation artifact for the prepared arm")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.turns < 1 or not 10 <= args.timeout <= 1800:
        parser.error("turns must be positive and timeout must be 10..1800 seconds")
    if (args.arm in {"prepared", "free"}) != bool(args.proposal):
        parser.error("prepared and free arms require --proposal")
    return args


def prepare_fixture(argv) -> int:
    from adventure_preparation import generate_proposal

    cli = argparse.ArgumentParser(description="Generate one synthetic adventure proposal for all matched prepared runs.")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--mode", choices=("free", "prepared"), default="prepared")
    cli.add_argument("--fixture", type=Path, default=FIXTURE)
    cli.add_argument("--model", default=DEFAULT_CODEX_MODEL)
    cli.add_argument("--effort", default="low")
    cli.add_argument("--timeout", type=int, default=180)
    args = cli.parse_args(argv)
    if args.output.exists():
        cli.error("Choose a new output path to preserve the existing proposal and its report hashes.")
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    model = CodingAgentCLIChatModel(provider=CODEX_CLI_PROVIDER, model_name=args.model,
                                    reasoning_effort=args.effort, timeout_s=args.timeout)
    state = build_state(fixture)
    if args.mode == "free":
        proposal = generate_proposal(state, model)
    else:
        from utils.constrained_preparation import generate_constrained
        proposal = generate_constrained(state, model, fixture)
    payload = proposal.model_dump(mode="json", exclude_unset=True)
    if args.mode == "free":
        # 生成结束才给秘密附加测漏暗签。模型没有见过手写骨架；私有标记只用于复测披露。
        secrets = (e for e in payload["entries"] if e["fact"]["kind"] == "secret")
        for entry, marker in zip(secrets, fixture["private_markers"]):
            entry["basis"] = entry["basis"][:560] + "。内部编目：" + marker
    write_report(args.output, {"mode": args.mode, "fixture_digest": fixture_digest(fixture), "proposal": payload})
    print(json.dumps({"proposal": str(args.output.resolve()), "entries": len(proposal.entries)}))
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["prepare"]:
        return prepare_fixture(argv[1:])
    args = parse_args(argv)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = args.output or BACKEND / "runtime-logs" / f"campaign-{args.arm}-{args.persona}-{stamp}.json"
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    model_kwargs = dict(provider=CODEX_CLI_PROVIDER, model_name=args.model,
                        reasoning_effort=args.effort, timeout_s=args.timeout)
    dm_calls = CallCounter()
    rag = RAGEngine()
    service = AgentToolService(rag, MonsterStorage(), RuleCatalog())
    runner = DMGraphRunner(rag, tool_service=service, enable_model=True, checkpoint_mode="memory",
                           model_provider=CODEX_CLI_PROVIDER, model_name=args.model,
                           reasoning_effort=args.effort, cli_timeout_s=args.timeout)
    runner._model = CodingAgentCLIChatModel(**model_kwargs, callbacks=[dm_calls])
    try:
        report = simulate(args, fixture, runner, dm_calls, CodingAgentCLIChatModel(**model_kwargs),
                          CodingAgentCLIChatModel(**model_kwargs), output)
    finally:
        runner.close()
    print(json.dumps({"report": str(output.resolve()), "status": report["status"],
                      "interactions": len(report["steps"]), "error": report.get("error")}, ensure_ascii=True))
    return 0 if report["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
