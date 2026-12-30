"""Simple JSON persistence for games, characters, and monster templates."""

import glob
import json
import os
import shutil
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from models import Character, CharacterSummary, GameState, GameSummary, MonsterSummary, MonsterTemplate

GAME_DIR = os.path.join(os.path.dirname(__file__), "Game")
CHAR_DIR = os.path.join(os.path.dirname(__file__), "Characters")
MONSTER_DIR = os.path.join(os.path.dirname(__file__), "Monsters")
REWIND_DIR = os.path.join(GAME_DIR, "_rewind")
PENDING_TURN_ACTION_MESSAGE = "当前有待完成的剧情选择，请先完成或取消，再执行本地动作或修改本局设置。"

_GAME_LOCKS = {}
_GAME_LOCKS_GUARD = threading.Lock()
_ACTIVE_GAME_LOCKS = threading.local()
_GAME_SUMMARY_CACHE: Dict[str, tuple[int, int, GameSummary]] = {}
_MONSTER_CATALOG_CACHE: Dict[tuple[str, int, int], Dict[str, Any]] = {}


class StateConflictError(RuntimeError):
    """旧请求不能覆盖此后已保存、删除或重建的游戏。"""


def atomic_write(path: str, content: bytes) -> None:
    """先完整写入同目录临时文件，再替换，失败时保留原文件。"""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".save-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def safe_file_stem(value: str) -> str:
    safe = "".join(c for c in value if c.isalnum() or c in (" ", "_", "-")).strip()
    return safe or "untitled"


class GameStorage:
    # Game state is stored as one JSON file per game id.
    def __init__(self):
        os.makedirs(GAME_DIR, exist_ok=True)
        os.makedirs(REWIND_DIR, exist_ok=True)

    def _get_path(self, game_id: str) -> str:
        return os.path.join(GAME_DIR, f"{safe_file_stem(game_id)}.json")

    def _get_rewind_dir(self, game_id: str) -> str:
        return os.path.join(REWIND_DIR, safe_file_stem(game_id))

    def _get_rewind_path(self, game_id: str, message_index: int) -> str:
        return os.path.join(self._get_rewind_dir(game_id), f"{int(message_index):06d}.json")

    @contextmanager
    def _lock(self, game_id: str):
        key = os.path.normcase(os.path.abspath(self._get_path(game_id)))
        with _GAME_LOCKS_GUARD:
            lock = _GAME_LOCKS.setdefault(key, threading.RLock())
        with lock:
            active = getattr(_ACTIVE_GAME_LOCKS, "paths", set())
            if key in active:
                yield
                return
            # 进程内锁之外再锁稳定的旁路文件，覆盖重复启动或多 worker 的同一存档提交。
            lock_dir = os.path.join(GAME_DIR, "_locks")
            os.makedirs(lock_dir, exist_ok=True)
            with open(os.path.join(lock_dir, safe_file_stem(game_id) + ".lock"), "a+b") as handle:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0, os.SEEK_END)
                    if handle.tell() == 0:
                        handle.write(b"\0")
                        handle.flush()
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                active.add(key)
                _ACTIVE_GAME_LOCKS.paths = active
                try:
                    yield
                finally:
                    active.remove(key)
                    if os.name == "nt":
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _check_version(self, game_id: str, expected_version: str, *, require_existing: bool = False) -> Optional[dict]:
        path = self._get_path(game_id)
        if not os.path.exists(path):
            if expected_version or require_existing:
                raise StateConflictError("游戏已删除或变化，请重新加载后再操作。")
            return
        with open(path, "r", encoding="utf-8") as handle:
            current = json.load(handle)
        if str(current.get("state_version") or "") != expected_version:
            raise StateConflictError("游戏已有较新的修改，本次旧结果未保存；请重新加载后重试。")
        return current

    @staticmethod
    def _save_metadata(game_id: str, state: GameState):
        return {
            "game_id": game_id, "title": state.title or game_id,
            "created_at": state.created_at or now_iso(), "updated_at": now_iso(),
            "state_version": uuid4().hex,
        }

    def save_game(self, game_id: str, state: GameState, *, expected_version: Optional[str] = None) -> None:
        with self._lock(game_id):
            current_payload = self._check_version(game_id, state.state_version if expected_version is None else expected_version)
            # 恢复/回退走显式 save_turn；普通写入不能越过正在等待玩家选择的事务。
            if current_payload and current_payload.get("pending_turn"):
                raise StateConflictError(PENDING_TURN_ACTION_MESSAGE)
            metadata = self._save_metadata(game_id, state)
            content = state.model_copy(update=metadata).model_dump_json(indent=2).encode("utf-8")
            atomic_write(self._get_path(game_id), content)
            for key, value in metadata.items():
                setattr(state, key, value)

    def save_turn(self, game_id: str, state: GameState, *, expected_version: str,
                  snapshots: dict[int, GameState], prune_from: int) -> None:
        # 模型完成前不碰原分支。先验证版本、完成全部序列化，再在锁内发布快照和主状态。
        with self._lock(game_id):
            self._check_version(game_id, expected_version, require_existing=True)
            metadata = self._save_metadata(game_id, state)
            game_content = state.model_copy(update=metadata).model_dump_json(indent=2).encode("utf-8")
            contents = {
                self._get_rewind_path(game_id, index): snapshot.model_dump_json(indent=2).encode("utf-8")
                for index, snapshot in snapshots.items()
            }
            previous = {}
            for path in contents:
                if os.path.exists(path):
                    with open(path, "rb") as handle:
                        previous[path] = handle.read()
                else:
                    previous[path] = None
            published = []
            try:
                for path, content in contents.items():
                    atomic_write(path, content)
                    published.append(path)
                atomic_write(self._get_path(game_id), game_content)
            except Exception:
                for path in reversed(published):
                    if previous[path] is None:
                        os.remove(path)
                    else:
                        atomic_write(path, previous[path])
                raise
            for key, value in metadata.items():
                setattr(state, key, value)
            # 旧分支清理在提交后进行；残留的未来索引不能通过消息索引校验访问。
            self.prune_rewind_snapshots_from(game_id, prune_from, keep=set(snapshots))

    def load_game(self, game_id: str) -> Optional[GameState]:
        with self._lock(game_id):
            return self._load_game(game_id)

    def _load_game(self, game_id: str) -> Optional[GameState]:
        path = self._get_path(game_id)
        if not os.path.exists(path):
            return None

        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            state = GameState.model_validate(data)
            from class_resources import migrate_game
            from rules_catalog import unpack_game_equipment_packs
            migrate_game(state, data)
            unpack_game_equipment_packs(state)
            if not state.game_id:
                state.game_id = game_id
            if not state.title:
                state.title = state.game_id
            return state
        except (OSError, UnicodeError, json.JSONDecodeError, ValidationError) as exc:
            print(f"Error loading game {game_id}: {exc}")
            return None

    def list_games(self) -> List[str]:
        return [summary.game_id for summary in self.list_game_summaries()]

    def list_game_summaries(self) -> List[GameSummary]:
        summaries: List[GameSummary] = []
        seen_paths: set[str] = set()
        for path in glob.glob(os.path.join(GAME_DIR, "*.json")):
            abs_path = os.path.abspath(path)
            seen_paths.add(abs_path)
            try:
                st = os.stat(abs_path)
                sig = (st.st_mtime_ns, st.st_size)
            except OSError:
                continue
            cached = _GAME_SUMMARY_CACHE.get(abs_path)
            if cached is not None and (cached[0], cached[1]) == sig:
                summaries.append(cached[2].model_copy(deep=True))
                continue
            game_id = os.path.splitext(os.path.basename(path))[0]
            state = self.load_game(game_id)
            if state:
                summary = state.to_summary()
                try:
                    st_after = os.stat(abs_path)
                    _GAME_SUMMARY_CACHE[abs_path] = (st_after.st_mtime_ns, st_after.st_size, summary.model_copy(deep=True))
                except OSError:
                    pass
                summaries.append(summary)

        for stale in list(_GAME_SUMMARY_CACHE.keys()):
            if stale not in seen_paths:
                _GAME_SUMMARY_CACHE.pop(stale, None)

        summaries.sort(key=lambda item: item.updated_at or "", reverse=True)
        return summaries

    def delete_game(self, game_id: str) -> None:
        with self._lock(game_id):
            path = self._get_path(game_id)
            _GAME_SUMMARY_CACHE.pop(os.path.abspath(path), None)
            if os.path.exists(path):
                os.remove(path)
            rewind_dir = self._get_rewind_dir(game_id)
            if os.path.isdir(rewind_dir):
                shutil.rmtree(rewind_dir)

    def save_rewind_snapshot(self, game_id: str, message_index: int, state: GameState) -> None:
        if message_index < 0:
            return
        snapshot = state.model_copy(deep=True)
        snapshot.game_id = game_id
        snapshot.title = snapshot.title or game_id

        rewind_dir = self._get_rewind_dir(game_id)
        os.makedirs(rewind_dir, exist_ok=True)
        content = snapshot.model_dump_json(indent=2).encode("utf-8")
        with self._lock(game_id):
            atomic_write(self._get_rewind_path(game_id, message_index), content)

    def load_rewind_snapshot(self, game_id: str, message_index: int) -> Optional[GameState]:
        with self._lock(game_id):
            return self._load_rewind_snapshot(game_id, message_index)

    def _load_rewind_snapshot(self, game_id: str, message_index: int) -> Optional[GameState]:
        path = self._get_rewind_path(game_id, message_index)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            state = GameState.model_validate(data)
            from class_resources import migrate_game
            from rules_catalog import unpack_game_equipment_packs
            migrate_game(state, data)
            unpack_game_equipment_packs(state)
            state.game_id = game_id
            state.title = state.title or game_id
            return state
        except (OSError, UnicodeError, json.JSONDecodeError, ValidationError) as exc:
            print(f"Error loading rewind snapshot {game_id}@{message_index}: {exc}")
            return None

    def prune_rewind_snapshots_from(self, game_id: str, message_index: int, *, keep=None) -> None:
        rewind_dir = self._get_rewind_dir(game_id)
        if not os.path.isdir(rewind_dir):
            return
        for path in glob.glob(os.path.join(rewind_dir, "*.json")):
            try:
                index = int(os.path.splitext(os.path.basename(path))[0])
            except ValueError:
                continue
            if index >= message_index and index not in (keep or set()):
                try:
                    os.remove(path)
                except OSError:
                    # 已提交新状态时清理失败不能将成功事务伪装成失败；后续写入会再次清理。
                    pass


class CharacterStorage:
    # Character templates are reusable across multiple games.
    def __init__(self):
        os.makedirs(CHAR_DIR, exist_ok=True)

    def _get_path(self, character_id: str) -> str:
        return os.path.join(CHAR_DIR, f"{safe_file_stem(character_id)}.json")

    def save_character(self, char: Character) -> None:
        path = self._get_path(char.character_id)
        atomic_write(path, char.model_dump_json(indent=2).encode("utf-8"))

    def _load_path(self, path: str) -> Optional[Character]:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            character = Character.model_validate(data)
            from class_resources import migrate_character
            migrate_character(character, data)
            return character
        except (OSError, UnicodeError, json.JSONDecodeError, ValidationError):
            return None

    def has_character(self, character_id: str) -> bool:
        if not character_id:
            return False
        direct_path = self._get_path(character_id)
        if os.path.exists(direct_path):
            return True
        for path in glob.glob(os.path.join(CHAR_DIR, "*.json")):
            character = self._load_path(path)
            if character and character.character_id == character_id:
                return True
        return False

    def allocate_character_id(self) -> str:
        from models import random_id
        candidate = random_id("char")
        while self.has_character(candidate):
            candidate = random_id("char")
        return candidate

    def _find_character_entry(self, identifier: str) -> tuple[Optional[str], Optional[Character]]:
        if not identifier:
            return None, None
        direct_path = self._get_path(identifier)
        if os.path.exists(direct_path):
            loaded = self._load_path(direct_path)
            if loaded:
                return direct_path, loaded

        name_fallback: tuple[Optional[str], Optional[Character]] = (None, None)
        for path in sorted(glob.glob(os.path.join(CHAR_DIR, "*.json"))):
            character = self._load_path(path)
            if not character:
                continue
            if character.character_id == identifier:
                return path, character
            if name_fallback[1] is None and character.name == identifier:
                name_fallback = (path, character)
        return name_fallback

    def load_character(self, identifier: str) -> Optional[Character]:
        _, character = self._find_character_entry(identifier)
        return character

    def list_characters(self) -> List[str]:
        return [summary.name for summary in self.list_character_summaries()]

    def list_character_summaries(self) -> List[CharacterSummary]:
        summaries: List[CharacterSummary] = []
        for path in glob.glob(os.path.join(CHAR_DIR, "*.json")):
            character = self._load_path(path)
            if character:
                summaries.append(character.to_summary())

        summaries.sort(key=lambda item: (item.name, item.level, item.class_name, item.character_id))
        return summaries

    def delete_character(self, identifier: str) -> bool:
        matched_path, character = self._find_character_entry(identifier)
        if not character:
            return False

        path = matched_path or self._get_path(character.character_id)
        if not os.path.exists(path):
            return False

        os.remove(path)
        return True


class MonsterStorage:
    # Monster templates are long-lived content assets.
    COMMON_ALIASES: Dict[str, str] = {
        "肯库": "mon-mm25-kenku",
        "肯库鸦人": "mon-mm25-kenku",
        "天狗鸦人": "mon-mm25-kenku",
        "kenku": "mon-mm25-kenku",
        "哥布林": "mon-mm25-goblin-warrior",
        "地精": "mon-mm25-goblin-warrior",
        "goblin": "mon-mm25-goblin-warrior",
        "大地精": "mon-mm25-hobgoblin-warrior",
        "hobgoblin": "mon-mm25-hobgoblin-warrior",
        "熊地精": "mon-mm25-bugbear-warrior",
        "bugbear": "mon-mm25-bugbear-warrior",
        "狗头人": "mon-mm25-kobold-warrior",
        "kobold": "mon-mm25-kobold-warrior",
        "豺狼人": "mon-mm25-gnoll-warrior",
        "鬣狗人": "mon-mm25-gnoll-warrior",
        "gnoll": "mon-mm25-gnoll-warrior",
        "蜥蜴人": "mon-mm25-lizardfolk-geomancer",
        "lizardfolk": "mon-mm25-lizardfolk-geomancer",
        "蛇人": "mon-mm25-yuan-ti-infiltrator",
        "袁氏蛇人": "mon-mm25-yuan-ti-infiltrator",
        "yuan-ti": "mon-mm25-yuan-ti-infiltrator",
        "鲨华鱼人": "mon-mm25-sahuagin-warrior",
        "sahuagin": "mon-mm25-sahuagin-warrior",
        "寇涛鱼人": "mon-mm25-kuo-toa",
        "kuo-toa": "mon-mm25-kuo-toa",
    }
    _NON_ENTITY_COMPOUND_SUFFIXES = ("头骨", "徽记", "公会", "酒馆", "旅店", "纹饰", "图腾", "雕像", "巷", "街")

    def __init__(self):
        os.makedirs(MONSTER_DIR, exist_ok=True)
        self._summary_cache_key: Optional[tuple[str, int, int]] = None
        self._summary_cache: List[MonsterSummary] = []
        self._catalog_cache_key: Optional[tuple[str, int, int]] = None
        self._templates_by_id: Dict[str, MonsterTemplate] = {}
        self._lookup_index: Dict[str, str] = {}
        self._english_names: Dict[str, str] = {}
        self._cn_scan_terms: List[tuple[str, str]] = []
        self._en_scan_patterns: List[tuple[Any, str]] = []

    def _get_path(self, monster_id: str) -> str:
        return os.path.join(MONSTER_DIR, f"{safe_file_stem(monster_id)}.json")

    def save_monster(self, monster: MonsterTemplate) -> None:
        path = self._get_path(monster.monster_id)
        atomic_write(path, monster.model_dump_json(indent=2).encode("utf-8"))
        _MONSTER_CATALOG_CACHE.clear()
        self._summary_cache_key = None
        self._catalog_cache_key = None

    def _load_path(self, path: str) -> Optional[MonsterTemplate]:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return MonsterTemplate.model_validate(data)
        except (OSError, UnicodeError, json.JSONDecodeError, ValidationError):
            return None

    @staticmethod
    def _extract_english_name(notes: str) -> str:
        import re as _re

        match = _re.search(r"英文名[：:]\s*([^\r\n]+)", str(notes or ""))
        return match.group(1).strip() if match else ""

    def _ensure_catalog_index(self) -> None:
        import re as _re

        abs_dir = os.path.abspath(MONSTER_DIR)
        paths = glob.glob(os.path.join(abs_dir, "*.json"))
        try:
            dir_mtime = os.stat(abs_dir).st_mtime_ns
        except OSError:
            dir_mtime = 0
        cache_key = (abs_dir, dir_mtime, len(paths))
        if self._catalog_cache_key == cache_key:
            return

        shared = _MONSTER_CATALOG_CACHE.get(cache_key)
        if shared is not None:
            self._templates_by_id = shared["templates_by_id"]
            self._lookup_index = shared["lookup_index"]
            self._english_names = shared["english_names"]
            self._cn_scan_terms = shared["cn_scan_terms"]
            self._en_scan_patterns = shared["en_scan_patterns"]
            self._summary_cache = shared["summaries"]
            self._catalog_cache_key = cache_key
            self._summary_cache_key = cache_key
            return

        templates_by_id: Dict[str, MonsterTemplate] = {}
        lookup_index: Dict[str, str] = {}
        english_names: Dict[str, str] = {}
        cn_terms: Dict[str, str] = {}
        en_terms: Dict[str, str] = {}

        for path in sorted(paths):
            monster = self._load_path(path)
            if not monster:
                continue
            mid = monster.monster_id
            templates_by_id[mid] = monster
            lookup_index[mid.casefold()] = mid
            clean_name = monster.name.strip()
            if clean_name:
                lookup_index[clean_name.casefold()] = mid
                if len(clean_name) >= 2:
                    cn_terms[clean_name] = mid
            en_name = self._extract_english_name(monster.notes)
            if en_name:
                english_names[mid] = en_name
                lookup_index[en_name.casefold()] = mid
                base_en = _re.split(r"\s*\(", en_name, maxsplit=1)[0].strip()
                if len(base_en) >= 3:
                    lookup_index.setdefault(base_en.casefold(), mid)
                    en_terms[base_en.casefold()] = mid

        for alias, target_mid in self.COMMON_ALIASES.items():
            if target_mid in templates_by_id:
                lookup_index.setdefault(alias.casefold(), target_mid)
                if any("\u4e00" <= ch <= "\u9fff" for ch in alias) and len(alias) >= 2:
                    cn_terms.setdefault(alias, target_mid)
                elif len(alias) >= 3:
                    en_terms.setdefault(alias.casefold(), target_mid)

        # 长词优先匹配（例如先匹配“地精咒术师”再回退“地精”）
        self._templates_by_id = templates_by_id
        self._lookup_index = lookup_index
        self._english_names = english_names
        self._cn_scan_terms = sorted(cn_terms.items(), key=lambda kv: (-len(kv[0]), kv[0]))
        self._en_scan_patterns = [
            (_re.compile(rf"\b{_re.escape(term)}\b", _re.IGNORECASE), mid)
            for term, mid in sorted(en_terms.items(), key=lambda kv: (-len(kv[0]), kv[0]))
        ]
        summaries = sorted((m.to_summary() for m in templates_by_id.values()), key=lambda item: item.name)
        self._summary_cache = summaries
        self._catalog_cache_key = cache_key
        self._summary_cache_key = cache_key
        _MONSTER_CATALOG_CACHE.clear()
        _MONSTER_CATALOG_CACHE[cache_key] = {
            "templates_by_id": self._templates_by_id,
            "lookup_index": self._lookup_index,
            "english_names": self._english_names,
            "cn_scan_terms": self._cn_scan_terms,
            "en_scan_patterns": self._en_scan_patterns,
            "summaries": summaries,
        }

    def load_monster(self, identifier: str) -> Optional[MonsterTemplate]:
        clean = str(identifier or "").strip()
        if not clean:
            return None
        self._ensure_catalog_index()
        if clean in self._templates_by_id:
            return self._templates_by_id[clean].model_copy(deep=True)
        matched_id = self._lookup_index.get(clean.casefold())
        if matched_id and matched_id in self._templates_by_id:
            return self._templates_by_id[matched_id].model_copy(deep=True)
        direct_path = self._get_path(clean)
        if os.path.exists(direct_path):
            loaded = self._load_path(direct_path)
            if loaded:
                return loaded
        return None

    def find_best_template(self, text: str) -> Optional[MonsterTemplate]:
        matches = self.match_templates_in_text(text, limit=1)
        return matches[0] if matches else None

    def match_templates_in_text(self, text: str, *, limit: int = 3) -> List[MonsterTemplate]:
        raw = str(text or "").strip()
        if not raw or limit <= 0:
            return []
        self._ensure_catalog_index()
        matched_ids: List[str] = []
        consumed_spans: List[tuple[int, int]] = []

        def _overlaps(start: int, end: int) -> bool:
            return any(not (end <= s or start >= e) for s, e in consumed_spans)

        for term, mid in self._cn_scan_terms:
            pos = raw.find(term)
            while pos >= 0:
                end = pos + len(term)
                if not _overlaps(pos, end):
                    tail = raw[end : end + 2]
                    if len(term) <= 2 and any(tail.startswith(sfx) for sfx in self._NON_ENTITY_COMPOUND_SUFFIXES):
                        pos = raw.find(term, end)
                        continue
                    consumed_spans.append((pos, end))
                    if mid not in matched_ids:
                        matched_ids.append(mid)
                        if len(matched_ids) >= limit:
                            return [self._templates_by_id[m].model_copy(deep=True) for m in matched_ids]
                    break
                pos = raw.find(term, pos + 1)

        for pattern, mid in self._en_scan_patterns:
            if mid in matched_ids:
                continue
            if pattern.search(raw):
                matched_ids.append(mid)
                if len(matched_ids) >= limit:
                    break

        return [self._templates_by_id[m].model_copy(deep=True) for m in matched_ids]

    def format_template_brief(self, monster: MonsterTemplate) -> str:
        from actor_gear import format_template_gear_brief
        from scene_actors import creature_type as canonical_creature_type

        self._ensure_catalog_index()
        en_name = self._english_names.get(monster.monster_id, "")
        en_part = f" ({en_name})" if en_name else ""
        canon_type = canonical_creature_type(monster.creature_type)
        non_humanoid_note = "，注意：MM25 中并非类人生物 Humanoid" if canon_type and canon_type != "humanoid" else ""
        st = monster.stats
        stats_text = (
            f"STR {st.strength} DEX {st.dexterity} CON {st.constitution} "
            f"INT {st.intelligence} WIS {st.wisdom} CHA {st.charisma}"
        )
        saves_text = ", ".join(f"{k}+{v}" if int(v) >= 0 else f"{k}{v}" for k, v in (monster.saving_throws or {}).items() if int(v) != 0)
        skills_text = ", ".join(f"{k}+{v}" for k, v in (monster.skills or {}).items())
        traits_text = "；".join(f"{t.name}（{t.description[:60]}）" for t in (monster.traits or [])[:2])
        actions_text = "；".join(f"{a.name}（{a.description[:70]}）" for a in (monster.actions or [])[:2])
        gear_brief = format_template_gear_brief(monster)
        parts = [
            f"[MM25 权威怪物模板] {monster.name}{en_part}",
            f'template_ref="{monster.monster_id}"',
            f"生物类型: {monster.creature_type} ({canon_type or 'unknown'}{non_humanoid_note})",
            f"CR {monster.challenge_rating}",
            f"AC {monster.ac}",
            f"HP {monster.hp_max}",
            f"六维: {stats_text}",
        ]
        if saves_text:
            parts.append(f"熟练豁免: {saves_text}")
        if skills_text:
            parts.append(f"技能: {skills_text}")
        if gear_brief:
            parts.append(f"默认装备(可按剧情增删替换): {gear_brief}")
        if traits_text:
            parts.append(f"特质: {traits_text}")
        if actions_text:
            parts.append(f"动作: {actions_text}")
        return " | ".join(parts)

    def list_monster_summaries(self) -> List[MonsterSummary]:
        self._ensure_catalog_index()
        if self._summary_cache_key == self._catalog_cache_key:
            return [item.model_copy() for item in self._summary_cache]
        summaries = [monster.to_summary() for monster in self._templates_by_id.values()]
        summaries.sort(key=lambda item: item.name)
        self._summary_cache = summaries
        self._summary_cache_key = self._catalog_cache_key
        return [item.model_copy() for item in summaries]
