"""LangChain tool adapters backed by the authoritative AgentToolService."""

from typing import Any, Dict

from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import Command

from agent_tools import merge_patch
from models import GameState
from combat_flow import after_tool
from world_state import WORLD_TOOLS, Clock, clock_event_excerpt

from .specs import AGENT_SPECS, AgentRole
from .state import DMBrainState


class AgentToolFactory:
    """Create real tools for a runtime actor while preserving local guardrails."""

    def __init__(self, role: AgentRole, runner: Any):
        self.role = role
        self.runner = runner
        self.tool_names = frozenset(AGENT_SPECS[role].tool_names)

    def create_all(self) -> Dict[str, BaseTool]:
        return {name: self.create(name) for name in sorted(self.tool_names)}

    def create(self, tool_name: str) -> BaseTool:
        if tool_name not in self.tool_names:
            raise KeyError(f"{self.role.value} does not own tool: {tool_name}")
        contract = self.runner.tool_registry.get(tool_name)
        if contract is None:
            raise KeyError(f"Unknown registered tool: {tool_name}")

        def execute(runtime: ToolRuntime[None, DMBrainState], **kwargs: Any) -> Command:
            return self._execute(tool_name, runtime, dict(kwargs))

        return StructuredTool.from_function(
            func=execute,
            name=tool_name,
            description=str(contract.schema.get("description") or f"Execute {tool_name}."),
            args_schema=dict(contract.schema.get("parameters") or {"type": "object", "properties": {}}),
        )

    def _execute(
        self,
        tool_name: str,
        runtime: ToolRuntime[None, DMBrainState],
        args: Dict[str, Any],
    ) -> Command:
        graph_state = dict(runtime.state)
        state = GameState.model_validate(graph_state["game_state"])
        before = state.model_copy(deep=True)
        allowed_tools = [
            name
            for name in graph_state.get("allowed_tools", [])
            if name in self.tool_names
        ]
        guardrail = self.runner.tool_registry.validate_call(
            state=state,
            tool_name=tool_name,
            args=args,
            allowed_tools=allowed_tools,
        )
        player_choice_cancelled = False

        if not guardrail.ok:
            execution = self.runner._tool_error_execution(
                tool_name,
                guardrail.error,
                guardrail.metadata,
            )
        else:
            repair_error = self.runner._repair_tool_call_error(
                graph_state,
                tool_name,
                guardrail.args,
            )
            if repair_error:
                execution = self.runner._tool_error_execution(
                    tool_name,
                    repair_error,
                    guardrail.metadata,
                )
            elif (tool_name == "report_rule_conflict"
                  and any(self.runner._tool_result_payloads(graph_state, name) for name in
                          ('attack_target', 'cast_spell', 'use_feature', 'use_item', 'advance_time', 'adjust_hp', 'add_inventory_item', 'adjust_currency'))
                  and not graph_state.get('unresolved_operations')
                  and not any(p.get('valid') is False for p in self.runner._tool_result_payloads(graph_state, 'check_spell_sequence'))):
                execution = self.runner._tool_error_execution(tool_name,
                    "当前没有未解决的失败操作，已有成功结算。内部修复或本轮已发生的击杀不是玩家规则冲突；继续尚未执行的合法行动并叙述已确认结果，不能重做成功攻击。")
            elif tool_name == "request_player_choice":
                execution = self.runner._request_player_choice(graph_state, guardrail.args)
                player_choice_cancelled = bool(execution.error_response.get("cancelled"))
            else:
                from d20_bonuses import decision_context, graph_decision
                with decision_context(graph_decision):
                    execution = self.runner._execute_single_tool(state, tool_name, guardrail.args, allowed_tools)

        if execution.ok and tool_name not in WORLD_TOOLS:
            from d20_bonuses import expire
            expire(state)
            execution.state_patch['granted_dice'] = [b.model_dump(mode='json') for b in state.granted_dice]
        if not execution.ok:
            # 失败工具不能把部分结算发布给下一次模型调用。
            state = before
        tool_results = list(graph_state.get("tool_results", []))
        timeline_append = list(graph_state.get("timeline_append", []))
        state_delta = dict(graph_state.get("state_delta", {}))
        if execution.ok:
            if execution.timeline_event:
                state.timeline.append(execution.timeline_event)
                timeline_append.append(execution.timeline_event.model_dump(mode="json"))
            if execution.tool_result:
                tool_results.append(execution.tool_result.model_dump(mode="json"))
            if execution.state_patch:
                state_delta = merge_patch(state_delta, execution.state_patch)

        tool_round = int(graph_state.get("tool_call_rounds", 0) or 0) + 1
        trace_metadata = {
            "agent_name": self.role.value,
            "tool_call_count": 1,
            "tool_result_count": len(tool_results),
            "tool_round": tool_round,
            "tools": [
                {
                    "tool_name": tool_name,
                    "ok": execution.ok,
                    "error": execution.error,
                    **({"visibility": "hidden"} if tool_name in WORLD_TOOLS else {}),
                    "guardrail": dict(guardrail.metadata),
                }
            ],
        }
        if execution.ok and execution.timeline_event and any(
            isinstance(entry.fact, Clock) and entry.progress < entry.fact.segments for entry in state.world.entries.values()
        ):
            excerpt = clock_event_excerpt(execution.timeline_event)
            if excerpt:
                # 新事件在回合开头的议程中还不存在。只给 DM 的工具消息附上真实 ID，供本轮后续写入引用。
                execution.payload = {**execution.payload, "clock_evidence": {
                    "source_event_id": execution.timeline_event.event_id, "text": excerpt[:650]}}
        tool_message = ToolMessage(
            content=self.runner._tool_message_content(execution),
            tool_call_id=runtime.tool_call_id or tool_name,
            name=tool_name,
        )
        update = {
            "game_state": state.model_dump(mode="json"),
            "messages": [tool_message],
            "tool_results": tool_results,
            "timeline_append": timeline_append,
            "state_delta": state_delta,
            "tool_call_rounds": tool_round,
            "allowed_tools": allowed_tools,
            "active_agent": self.role.value,
            "node_traces": self.runner._append_node_trace(
                graph_state,
                "execute_tools",
                f"{self.role.value} ToolNode executed one registered tool.",
                trace_metadata,
                status="cancelled" if player_choice_cancelled else "completed" if execution.ok else "failed",
            ),
        }
        from resolution_protocol import update_failures
        # 被阶段拒绝的世界写入不能借“修复失败工具”取得本来没有的权限。
        if tool_name not in WORLD_TOOLS or tool_name in allowed_tools:
            update["unresolved_operations"] = update_failures(state, graph_state.get("unresolved_operations", []), tool_name, args, execution.ok, execution.error)
        if tool_name == "report_rule_conflict" and execution.ok:
            update["rules_feedback"] = {"message": execution.payload["message"]}
            update["turn_status"] = "rules_feedback"
        error_key = "" if execution.ok else f"{tool_name}: {execution.error}"
        update["last_tool_error"] = error_key
        update["repeated_tool_errors"] = (int(graph_state.get("repeated_tool_errors", 0)) + 1 if error_key == graph_state.get("last_tool_error") else 1) if error_key else 0
        if execution.ok:
            update["combat_flow"] = after_tool(before, state, graph_state.get("combat_flow", {}), tool_name)
        if player_choice_cancelled:
            # 玩家暂缓真正的剧情选择时，整个 staged transaction 回滚，不能留下选择前的依赖写入。
            update.update(
                {
                    "turn_status": "failed",
                    "final_response": "你暂时没有作出这个决定；本回合的待定变化均未提交。",
                }
            )
        return Command(
            update=update
        )
