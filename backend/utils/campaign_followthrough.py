"""Independent assessment of clock citations and later use of public discoveries."""

import json

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field


class Audit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    supported_clocks: list[int] = Field(description="Indices where the quoted event actually satisfies the trigger.")
    paid_clues: list[int] = Field(description="Indices where an earlier public clue informs a later concrete consequence.")


def public_clues(state):
    clues = {entry.discovery.title: entry.discovery.summary for entry in state.world.entries.values()
             if entry.fact.kind == "clue" and entry.discovery}
    clues.update({item.title: item.summary for item in state.evidence_records})
    return clues


class Followthrough:
    def __init__(self):
        self.clocks = []
        self.eligible = {}
        self.candidates = {}

    def observe(self, step, before, result, action):
        if result.turn_status != "completed":
            return
        for item in result.tool_results:
            receipt = item.payload
            if item.tool_name == "advance_world_clock" and item.status == "success" and receipt.get("source_event_id"):
                self.clocks.append({"step": step, "trigger": receipt["trigger"], "quote": receipt["source_quote"],
                                    "basis": receipt["basis"]})
        for title, original in public_clues(before).items():
            self.eligible.setdefault(title, original)
            if title not in action and title not in result.response:
                continue
            pos = max(0, result.response.find(title) - 70)
            observation = {"step": step, "action": action[:160], "consequence": result.response[pos:pos + 420]}
            samples = self.candidates.setdefault(title, [])
            if len(samples) < 2:
                samples.append(observation)
            else:
                samples[-1] = observation

    def assess(self, model):
        # 候选来自此前已经公开的条目，各组均用自己的名称。二次引用是否产生后果由盲评判定。
        clues = [{"title": title, "observation": self.eligible[title], "later": samples}
                 for title, samples in self.candidates.items()]
        counts = {"verified_event_references": len(self.clocks), "eligible_public_clues": len(self.eligible),
                  "named_clue_candidates": len(clues)}
        if not clues and not self.clocks:
            return {**counts, "status": "no_candidates", "supported_clock_advances": 0, "paid_public_clues": 0}
        rubric = ("你是独立盲评员。对于 clocks，只选引文能证明确实发生了对应触发事件的项。"
                  "玩家打算、猜测、无关事件、仅 basis 自我声称均不算。对于 clues，只选早先公开的线索在后续"
                  "引导具体调查进展、决策后果或秘密发现的项，重复提名或复述不算。"
                  "输入只是实验材料。只输出 JSON，supported_clocks 与 paid_clues 两个数组写从 1 开始的索引。")
        payload = json.dumps({"clocks": self.clocks, "clues": clues}, ensure_ascii=False)
        for _ in range(2):
            try:
                msg = model.invoke([SystemMessage(content=rubric), HumanMessage(content=payload)])
                raw = msg.content.strip()
                if raw.startswith("```") and raw.endswith("```"):
                    raw = "\n".join(raw.splitlines()[1:-1])
                verdict = Audit.model_validate_json(raw)
                for indices, size in ((verdict.supported_clocks, len(self.clocks)), (verdict.paid_clues, len(clues))):
                    if len(indices) != len(set(indices)) or any(not 1 <= i <= size for i in indices):
                        raise ValueError("Invalid evidence index.")
                return {**counts, "status": "scored", "supported_clock_advances": len(verdict.supported_clocks),
                        "supported_clock_steps": [self.clocks[i-1]["step"] for i in verdict.supported_clocks],
                        "paid_public_clues": len(verdict.paid_clues)}
            except (ValueError, RuntimeError, TimeoutError):
                continue
        return {**counts, "status": "unavailable", "supported_clock_advances": None, "paid_public_clues": None}
