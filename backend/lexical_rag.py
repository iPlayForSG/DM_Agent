"""Deterministic rules lookup used when vector embeddings are unavailable."""

from __future__ import annotations

import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence


SUPPORTED_RULE_SUFFIXES = {".md", ".txt"}

FLANKING_TRIGGER_TERMS = ("包夹", "夹击", "flanking", "前后夹击")
SURROUND_POSITIONING_TERMS = ("包围", "围攻", "卡位", "贴脸", "贴身远程", "近战射箭")

QUERY_SYNONYM_EXPANSIONS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        (*FLANKING_TRIGGER_TERMS, "包围", "围攻", "卡位"),
        (
            "接近战时的远程攻击",
            "借机攻击",
            "穿过其他生物",
            "协助 Help",
            "集群战术",
            "守护 Protection",
        ),
    ),
    (("贴脸", "贴身远程", "贴身射击", "近战射箭", "近战施法"), ("接近战时的远程攻击", "Ranged Attacks in Close Combat")),
    (("借机", "aoo"), ("借机攻击", "Opportunity Attack")),
    (("推撞", "撞倒", "擒抱", "抱摔"), ("徒手打击", "Unarmed Strike", "受擒", "倒地")),
    (("双持", "副手攻击"), ("轻型", "双武器战斗", "迅击")),
    (("突袭", "偷袭开怪"), ("突袭", "先攻", "躲藏")),
    (("濒死", "倒地抢救"), ("生命值降至0点", "死亡豁免")),
    (("大成功", "大失败"), ("重击", "自然20", "D20检定")),
)

DND2024_FLANKING_CLARIFICATION_CONTENT = (
    "### D&D 2024 站位、包夹与围攻裁定说明\n\n"
    "《玩家手册 2024》与《城主指南 2024》已正式移除 2014 版可选「夹击（Flanking）」规则："
    "**多名角色前后包夹或包围同一敌人时，既不会自动令攻击者的近战攻击获得优势，也不会令被包围者的近战攻击陷入劣势。**\n\n"
    "贴身包夹在 D&D 2024 正式规则中实际触发的机制如下：\n"
    "1. **接近战时的远程攻击（Ranged Attacks in Close Combat）**：被贴身者 5 尺内只要存在可见且未陷入失能状态的敌人，"
    "其进行的**任何远程攻击检定**（弓弩、远程投掷、远程法术攻击）均具有**劣势**；若改用近战武器攻击则不受此劣势影响。\n"
    "2. **借机攻击与空间封锁**：敌人未执行【撤离（Disengage）】动作而离开任一贴身角色的触及范围时，会触发该角色的反应【借机攻击】；"
    "敌对生物占据的空间视为困难地形且不能在其中结束移动。\n"
    "3. **主动制造优劣势的配合手段**：① 近战盟友消耗主动作执行【协助（Help）】干扰目标，令同伴下一次对该目标的攻击检定获得**优势**；"
    "② 持盾且拥有【守护（Protection）】战斗风格者在盟友 5 尺内可用反应令敌人攻击陷入**劣势**；"
    "③ 2024 武器精通【削弱（Sap，如钉头锤/长剑）】命中后令目标下一次攻击检定具有**劣势**，或【推倒（Topple）】/徒手打击【推撞】令目标陷入**倒地**（5 尺内近战攻击倒地者具有优势，倒地者自身攻击具有劣势）；"
    "④ 游荡者【偷袭（Sneak Attack）】在目标 5 尺内有未失能盟友时可直接触发额外伤害；"
    "⑤ 仅数据卡明确印有【集群战术（Pack Tactics）】特性的生物在盟友贴身时自动获得攻击优势。"
)


def expand_rule_queries(queries: Sequence[str]) -> tuple[List[str], bool]:
    base = [unicodedata.normalize("NFKC", str(q or "")).casefold().strip() for q in queries if str(q or "").strip()]
    joined = " ".join(base)
    expanded = list(base)
    seen = set(base)
    needs_flanking_note = any(tok in joined for tok in (*FLANKING_TRIGGER_TERMS, "包围", "围攻"))
    for triggers, additions in QUERY_SYNONYM_EXPANSIONS:
        if any(trig in joined for trig in triggers):
            for add in additions:
                norm_add = unicodedata.normalize("NFKC", add).casefold().strip()
                if norm_add and norm_add not in seen:
                    seen.add(norm_add)
                    expanded.append(norm_add)
    return expanded, needs_flanking_note


def _source_authority_tier_and_bonus(source_folded: str) -> tuple[int, int]:
    if source_folded.startswith("核心规则/玩家手册2024") or source_folded.startswith("核心规则/城主指南2024"):
        return 0, 6
    if source_folded.startswith("核心规则/怪物图鉴2025"):
        return 1, 4
    if source_folded.startswith("核心规则/"):
        return 2, 2
    return 3, 0


@dataclass(frozen=True, slots=True)
class LexicalChunk:
    source: str
    chunk_index: int
    heading: str
    start_line: int
    end_line: int
    content: str
    aliases: str
    meta_searchable: str


def lexical_terms(text: str) -> List[str]:
    normalized = unicodedata.normalize("NFKC", str(text or "")).casefold()
    terms: List[str] = []
    seen = set()
    for token in re.findall(r"[a-z0-9_+\-]{2,}|[\u4e00-\u9fff]+", normalized):
        grams = [token]
        if re.fullmatch(r"[\u4e00-\u9fff]+", token) and len(token) > 2:
            grams.extend(token[index : index + 2] for index in range(len(token) - 1))
        for gram in grams:
            if gram in {"2024", "rules", "rule", "规则"} or gram in seen:
                continue
            seen.add(gram)
            terms.append(gram)
            if len(terms) >= 48:
                return terms
    return terms


class LexicalRuleIndex:
    """Build a small heading-aware in-memory index over Markdown/text rulebooks."""

    def __init__(self, source_roots: Sequence[Path], max_chunk_chars: int = 2400) -> None:
        self.source_roots = [Path(root) for root in source_roots]
        self.max_chunk_chars = max(400, int(max_chunk_chars))
        self.active_root: Path | None = None
        self.chunks: List[LexicalChunk] = []
        self.document_count = 0
        self.last_error = ""

    def refresh(self) -> bool:
        self.active_root = None
        self.chunks = []
        self.document_count = 0
        self.last_error = ""
        for root in self.source_roots:
            files = self._source_files(root)
            if not files:
                continue
            self.active_root = root
            self.document_count = len(files)
            for path in files:
                self.chunks.extend(self._chunk_file(path, root))
            if self.chunks:
                return True
        self.last_error = "No normalized or raw Markdown/text rule documents were found."
        return False

    def search(self, queries: Sequence[str], limit: int) -> List[Dict[str, Any]]:
        if not self.chunks and not self.refresh():
            return []
        normalized_queries = [unicodedata.normalize("NFKC", str(query or "")).casefold().strip() for query in queries if str(query or "").strip()]
        expanded_queries, needs_flanking_note = expand_rule_queries(normalized_queries)
        terms = lexical_terms(" ".join(expanded_queries))
        if not terms:
            return []

        has_core_2024_corpus = any(chunk.source.startswith("核心规则/") for chunk in self.chunks[:64]) or any(
            chunk.source.startswith("核心规则/") for chunk in self.chunks
        )
        scored: List[tuple[int, int, LexicalChunk]] = []
        for chunk in self.chunks:
            source = chunk.source.casefold()
            heading = chunk.heading.casefold()
            aliases = chunk.aliases
            meta = chunk.meta_searchable
            content_folded = chunk.content.casefold()
            score = 0
            for query in normalized_queries:
                if query and (query in meta or query in content_folded):
                    score += 16
            for syn_query in expanded_queries[len(normalized_queries) :]:
                if syn_query and (syn_query in meta or syn_query in content_folded):
                    score += 12
            for term in terms:
                if term in aliases:
                    score += 9
                if term in heading:
                    score += 7
                if term in source:
                    score += 5
                occurrences = meta.count(term) + content_folded.count(term)
                score += min(occurrences, 4) * 2
            if score > 0:
                tier, auth_bonus = _source_authority_tier_and_bonus(source)
                scored.append((score + auth_bonus, tier, chunk))
        scored.sort(key=lambda item: (-item[0], item[1], item[2].source, item[2].chunk_index))
        results: List[Dict[str, Any]] = []
        if needs_flanking_note and has_core_2024_corpus:
            results.append(
                {
                    "source": "核心规则/玩家手册2024·城主指南2024（站位与包夹勘误）",
                    "chunk_index": "0",
                    "heading": "D&D 2024 站位、包夹与围攻裁定说明",
                    "start_line": "1",
                    "end_line": "12",
                    "distance": "",
                    "content": DND2024_FLANKING_CLARIFICATION_CONTENT,
                    "_lexical_score": 999,
                    "_distance_value": 0.0,
                }
            )
        for score, _tier, chunk in scored:
            if len(results) >= max(1, limit):
                break
            results.append(
                {
                    "source": chunk.source,
                    "chunk_index": str(chunk.chunk_index),
                    "heading": chunk.heading,
                    "start_line": str(chunk.start_line),
                    "end_line": str(chunk.end_line),
                    "distance": "",
                    "content": chunk.content,
                    "_lexical_score": score,
                    "_distance_value": float("inf"),
                }
            )
        return results[: max(1, limit)]

    @staticmethod
    def _source_files(root: Path) -> List[Path]:
        if not root.exists():
            return []
        return sorted(
            (
                path
                for path in root.rglob("*")
                if path.is_file() and path.suffix.lower() in SUPPORTED_RULE_SUFFIXES
            ),
            key=lambda path: path.relative_to(root).as_posix().casefold(),
        )

    def _chunk_file(self, path: Path, root: Path) -> List[LexicalChunk]:
        text = unicodedata.normalize("NFKC", path.read_text(encoding="utf-8", errors="replace"))
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = text.splitlines()
        source = sys.intern(path.relative_to(root).as_posix())
        document_aliases = " ".join(
            match.group(1).strip()
            for line in lines
            if (match := re.match(r"^>\s*Search aliases:\s*(.+?)\s*$", line, re.IGNORECASE))
        )
        normalized_aliases = unicodedata.normalize("NFKC", document_aliases).casefold()
        heading_stack: List[str] = []
        chunks: List[LexicalChunk] = []
        buffer: List[str] = []
        start_line = 1

        def flush(end_line: int) -> None:
            nonlocal buffer, start_line
            content = "\n".join(buffer).strip()
            if content:
                for part_start, part in self._split_content(content):
                    chunk_index = len(chunks)
                    part_line_count = max(1, part.count("\n") + 1)
                    chunks.append(
                        LexicalChunk(
                            source=source,
                            chunk_index=chunk_index,
                            heading=" > ".join(heading_stack),
                            start_line=start_line + part_start,
                            end_line=min(end_line, start_line + part_start + part_line_count - 1),
                            content=part,
                            aliases=normalized_aliases,
                            meta_searchable=unicodedata.normalize(
                                "NFKC",
                                f"{source}\n{' > '.join(heading_stack)}\n{document_aliases}",
                            ).casefold(),
                        )
                    )
            buffer = []

        for line_number, line in enumerate(lines, start=1):
            match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
            if match:
                flush(line_number - 1)
                level = len(match.group(1))
                heading_stack = heading_stack[: level - 1]
                heading_stack.append(match.group(2).strip())
                start_line = line_number
            elif not buffer:
                start_line = line_number
            buffer.append(line.rstrip())
        flush(len(lines))
        return chunks

    def _split_content(self, content: str) -> Iterable[tuple[int, str]]:
        if len(content) <= self.max_chunk_chars:
            yield 0, content
            return
        lines = content.splitlines()
        current: List[str] = []
        current_chars = 0
        part_start = 0
        for line_index, line in enumerate(lines):
            projected = current_chars + len(line) + 1
            if current and projected > self.max_chunk_chars:
                yield part_start, "\n".join(current).strip()
                current = []
                current_chars = 0
                part_start = line_index
            current.append(line)
            current_chars += len(line) + 1
        if current:
            yield part_start, "\n".join(current).strip()
