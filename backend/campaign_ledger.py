"""Campaign ledger operations (evidence, search logs, milestones, and chapter progression) mixed into GameLogic."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from models import ChapterRecord, EvidenceRecord, SearchRecord


class CampaignLedgerMixin:
    """Authoritative campaign journal, evidence, search, and chapter mutations for GameLogic."""

    def record_evidence(
        self,
        title: str,
        summary: str,
        holder_ref: str = "",
        source_ref: str = "",
        location: str = "",
        tags: Optional[List[str]] = None,
        add_to_inventory: bool = True,
    ) -> Dict[str, Any]:
        normalized_title = title.strip()
        normalized_summary = summary.strip()
        resolved_source = self.resolve_display_label(source_ref)
        resolved_location = self.resolve_display_label(location)
        record = EvidenceRecord(
            title=normalized_title,
            summary=normalized_summary,
            source_ref=resolved_source,
            location=resolved_location,
            tags=list(tags or []),
        )

        patch: Dict[str, Any] = {}
        character = None
        if holder_ref:
            character = self.get_character(holder_ref)
            if not character:
                raise ValueError(f"Character not found for evidence holder: {holder_ref}")
            record.holder_character_id = character.character_id
            if add_to_inventory:
                inventory_result = self.add_inventory_item(
                    character_ref=character.character_id,
                    item_name=record.title,
                    quantity=1,
                    item_type="evidence",
                    notes=record.summary,
                    source=record.source_ref or record.location,
                    tags=record.tags,
                )
                if inventory_result:
                    patch = self._merge_patches(patch, inventory_result["patch"])

        self.state.evidence_records = [
            existing for existing in self.state.evidence_records if existing.evidence_id != record.evidence_id
        ]
        self.state.evidence_records.append(record)
        self.state.evidence_records.sort(key=lambda item: item.evidence_id)
        patch = self._merge_patches(
            patch,
            {"evidence_records": [item.model_dump(mode="json") for item in self.state.evidence_records]},
        )
        return {"evidence": record, "character": character, "patch": self._route_actor_patch(patch)}

    def record_search_outcome(
        self,
        searcher_ref: str,
        target_ref: str,
        summary: str,
        location: str = "",
        recovered_items: Optional[List[str]] = None,
        recovered_evidence_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        searcher = self.get_character(searcher_ref)
        if not searcher:
            raise ValueError(f"Character not found for search: {searcher_ref}")

        resolved_target = self.resolve_display_label(target_ref)
        resolved_location = self.resolve_display_label(location)
        record = SearchRecord(
            searcher_character_id=searcher.character_id,
            target_ref=resolved_target,
            location=resolved_location,
            summary=summary.strip(),
            recovered_items=list(recovered_items or []),
            recovered_evidence_ids=[
                self._resolve_evidence_ref(
                    evidence_ref,
                    holder_character_id=searcher.character_id,
                    location=resolved_location,
                )
                for evidence_ref in (recovered_evidence_ids or [])
            ],
        )
        self.state.search_records.append(record)
        self.state.search_records = self.state.search_records[-50:]
        self.append_adventure_log(
            f"{searcher.name} 搜查了 {record.target_ref or record.location or '现场'}：{record.summary}"
        )
        patch = {
            "search_records": [item.model_dump(mode="json") for item in self.state.search_records],
            "adventure_log": list(self.state.adventure_log),
        }
        return {"search_record": record, "character": searcher, "patch": self._route_actor_patch(patch)}

    def add_major_experience(self, character_ref: str, entry: str) -> Optional[Dict[str, Any]]:
        character = self.get_character(character_ref)
        if not character:
            return None

        text = entry.strip()
        if not text:
            return None

        is_new = text not in character.major_experiences
        if is_new:
            character.major_experiences.append(text)
            character.major_experiences = character.major_experiences[-20:]
            from chronicle import append_chronicle_entry

            append_chronicle_entry(self.state, "milestone", f"人物里程碑 · {character.name}", text)

        patch = {
            "characters": {
                character.character_id: {
                    "major_experiences": list(character.major_experiences)
                }
            },
            "campaign": {
                "chronicle_entries": list(self.state.campaign.chronicle_entries),
            },
        }
        return {"character": character, "entry": text, "patch": self._route_actor_patch(patch)}

    @staticmethod
    def _clean_chapter_title(raw_title: str, adventure_title: str = "") -> str:
        text = " ".join(str(raw_title or "").split()).strip()
        if not text:
            return text
        text = re.sub(
            r"^(?:第\s*[0-9一二三四五六七八九十百]+\s*[章节幕篇]|Chapter\s*\d+)\s*[:：·\-—]?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        adv_clean = " ".join(str(adventure_title or "").split()).strip()
        if adv_clean and text.startswith(adv_clean):
            rest = re.sub(r"^[\s:：·\-—]+", "", text[len(adv_clean) :]).strip()
            if rest:
                text = rest
        text = re.sub(
            r"^(?:第\s*[0-9一二三四五六七八九十百]+\s*[章节幕篇]|Chapter\s*\d+)\s*[:：·\-—]?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        return text or " ".join(str(raw_title or "").split()).strip()

    def _lookup_module_chapter_title(self, chapter_number: int) -> str:
        adv_id = str(self.state.campaign.selected_adventure_id or "").strip()
        if not adv_id or chapter_number <= 0:
            return ""
        try:
            from adventure_service import load_adventure_modules

            mod = load_adventure_modules().get(adv_id) or {}
            titles = mod.get("chapter_titles")
            if isinstance(titles, dict):
                return str(titles.get(str(chapter_number)) or titles.get(chapter_number) or "").strip()
        except Exception:
            return ""
        return ""

    def record_chapter_progress(
        self,
        title: str,
        summary: str,
        chapter_number: int = 0,
        completed: bool = True,
        next_chapter_title: str = "",
        next_chapter_summary: str = "",
    ) -> Dict[str, Any]:
        resolved_number = (
            int(chapter_number)
            if int(chapter_number or 0) > 0
            else len(self.state.campaign.completed_chapters) + 1
        )
        selected_adv = self.state.campaign.selected_adventure()
        adv_title = selected_adv.title if selected_adv else ""
        cleaned_title = self._clean_chapter_title(title, adv_title)
        cleaned_summary = str(summary or "").strip()
        record = ChapterRecord(
            chapter_number=resolved_number,
            title=cleaned_title,
            summary=cleaned_summary,
            status="completed" if completed else "in_progress",
        )

        if completed:
            remaining = [
                existing
                for existing in self.state.campaign.completed_chapters
                if existing.chapter_number != record.chapter_number
            ]
            remaining.append(record)
            remaining.sort(key=lambda item: item.chapter_number)
            self.state.campaign.completed_chapters = remaining
            log_entry = f"完成第 {record.chapter_number} 章《{record.title}》：{record.summary}"
            self.append_adventure_log(log_entry)
            from chronicle import append_chronicle_entry

            append_chronicle_entry(
                self.state,
                "chapter",
                f"完结第 {record.chapter_number} 章：{record.title}",
                record.summary,
            )
            for character in self.state.characters.values():
                experience_entry = f"完成第 {record.chapter_number} 章《{record.title}》：{record.summary}"
                if experience_entry not in character.major_experiences:
                    character.major_experiences.append(experience_entry)
                    character.major_experiences = character.major_experiences[-20:]

            # 完结本章后自动推进当前章节槽位至下一章，避免编年史顶部继续停留在已完结旧章
            next_num = record.chapter_number + 1
            resolved_next_title = (
                self._clean_chapter_title(next_chapter_title, adv_title)
                if str(next_chapter_title or "").strip()
                else self._lookup_module_chapter_title(next_num)
            )
            resolved_next_summary = str(next_chapter_summary or "").strip()
            self.state.campaign.current_chapter_number = next_num
            self.state.campaign.current_chapter_title = resolved_next_title or "新篇章待揭幕"
            self.state.campaign.current_chapter_summary = (
                resolved_next_summary
                or f"已完成第 {record.chapter_number} 章《{record.title}》，冒险正式迈入第 {next_num} 章。"
            )
            if resolved_next_title:
                append_chronicle_entry(
                    self.state,
                    "chapter",
                    f"推进第 {next_num} 章：{resolved_next_title}",
                    self.state.campaign.current_chapter_summary,
                )
        else:
            self.state.campaign.current_chapter_number = record.chapter_number
            self.state.campaign.current_chapter_title = record.title
            self.state.campaign.current_chapter_summary = record.summary
            from chronicle import append_chronicle_entry

            in_prog_title = f"推进第 {record.chapter_number} 章：{record.title}"
            last_entry = self.state.campaign.chronicle_entries[-1] if self.state.campaign.chronicle_entries else None
            if last_entry and last_entry.get("kind") == "chapter" and last_entry.get("title") == in_prog_title:
                last_entry["summary"] = record.summary[:320]
            else:
                append_chronicle_entry(self.state, "chapter", in_prog_title, record.summary)

        patch = {
            "campaign": {
                "current_chapter_number": self.state.campaign.current_chapter_number,
                "current_chapter_title": self.state.campaign.current_chapter_title,
                "current_chapter_summary": self.state.campaign.current_chapter_summary,
                "completed_chapters": [
                    chapter.model_dump(mode="json") for chapter in self.state.campaign.completed_chapters
                ],
                "chronicle_entries": list(self.state.campaign.chronicle_entries),
            },
            "adventure_log": list(self.state.adventure_log),
        }
        if completed:
            patch["characters"] = {
                character.character_id: {
                    "major_experiences": list(character.major_experiences)
                }
                for character in self.state.characters.values()
            }
        return {"chapter": record, "patch": self._route_actor_patch(patch)}
