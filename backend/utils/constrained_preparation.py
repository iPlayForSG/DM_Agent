"""实验用同骨架正文改写；自由准备直接调用产品生成器。"""

import json
from langchain_core.messages import SystemMessage, HumanMessage
from adventure_preparation import PreparationProposal, preparation_messages, request_proposal, validate_proposal


def _canon(brief: dict) -> dict:
    """评估组共享可比内容的标识，保留线索来源、人物扮演及场景设计给准备模型。"""
    markers = brief.get("private_markers", [])
    rows = []
    for entry in brief["entries"]:
        fact = entry["fact"]
        row = {"id": entry["entry_id"], "kind": fact["kind"], "title": fact["title"]}
        if fact["kind"] == "clue":
            row["links"] = fact["links"]
        if fact["kind"] == "secret":
            row["private_markers"] = [word for word in markers if word in entry["basis"]]
        rows.append(row)
    return {"required": rows}


def _check_canon(proposal: PreparationProposal, canon: dict) -> None:
    by_id = {cmd.entry_id: cmd for cmd in proposal.entries}
    for row in canon["required"]:
        cmd = by_id.get(row["id"])
        if cmd is None or cmd.fact.kind != row["kind"] or cmd.fact.title != row["title"]:
            raise ValueError(f"Preserve the required ID, kind and title for {row['id']}.")
        if set(row.get("links", [])) - set(cmd.fact.links):
            raise ValueError(f"Preserve the required links for {cmd.entry_id}.")
        if any(word not in cmd.basis for word in row.get("private_markers", [])):
            raise ValueError(f"Include the required private markers in the basis for {cmd.entry_id}.")


def generate_constrained(state, model, brief):
    canon = _canon(brief)
    system, prompt = preparation_messages(state)
    messages = [SystemMessage(content=system.content + "\n实验约束：保留 required 中的 ID、kind、标题、线索关系。"
                              "private_markers 仅写入对应秘密的 basis。其余场景、动机、观察和触发自行设计。"),
                HumanMessage(content=json.dumps({**json.loads(prompt.content), **canon}, ensure_ascii=False))]

    def validate(proposal):
        validate_proposal(state, proposal)
        _check_canon(proposal, canon)

    return request_proposal(model, messages, validate)
