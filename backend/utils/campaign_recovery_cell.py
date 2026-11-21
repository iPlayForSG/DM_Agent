"""Keep a synthetic game in memory while a simulated role's local CLI inspection recovers."""

import json
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import time

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class BeforeRequestRetry:
    def __init__(self, model):
        self.model = model
        self.preflight_timeouts = 0

    def invoke(self, messages):
        # 仅重新尝试尚未发给模型的相同消息。DM 仍走原生图、原有预检和原回合 deadline。
        for delay in (0, 5, 15, 30, 60, 120):
            if delay:
                time.sleep(delay)
            try:
                return self.model.invoke(messages)
            except subprocess.TimeoutExpired as exc:
                cmd = exc.cmd
                if not isinstance(cmd, (list, tuple)) or list(cmd[1:]) != ["mcp", "list", "--json"]:
                    raise
                self.preflight_timeouts += 1
                if delay == 120:
                    raise


def main(argv):
    from utils import campaign_eval as ev
    args = ev.parse_args(argv)
    if not args.output:
        raise ValueError("Recovery requires the matrix cell's output path.")
    fixture = json.loads(args.fixture.read_bytes())
    transport = dict(provider=ev.CODEX_CLI_PROVIDER, model_name=args.model,
                     reasoning_effort=args.effort, timeout_s=args.timeout)
    class LocalDiagnostics(ev.CallCounter):
        dm_preflight_timeouts = 0

        def on_llm_error(self, error, **kwargs):
            if isinstance(error, subprocess.TimeoutExpired) and isinstance(error.cmd, (list, tuple)):
                if list(error.cmd[1:]) == ["mcp", "list", "--json"]:
                    self.dm_preflight_timeouts += 1

    counter = LocalDiagnostics()
    rag = ev.RAGEngine()
    runner = ev.DMGraphRunner(rag, tool_service=ev.AgentToolService(rag, ev.MonsterStorage(), ev.RuleCatalog()),
                              enable_model=True, checkpoint_mode="memory", model_provider=ev.CODEX_CLI_PROVIDER,
                              model_name=args.model, reasoning_effort=args.effort, cli_timeout_s=args.timeout)
    runner._model = ev.CodingAgentCLIChatModel(**transport, callbacks=[counter])
    player = BeforeRequestRetry(ev.CodingAgentCLIChatModel(**transport))
    judge = BeforeRequestRetry(ev.CodingAgentCLIChatModel(**transport))
    try:
        report = ev.simulate(args, fixture, runner, counter, player, judge, args.output)
    finally:
        runner.close()
        ev.write_report(args.output.with_suffix(".local-retries.json"), {
            "wrapper_sha256": sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "local_probe_limit_s": 10, "player_preflight_timeouts": player.preflight_timeouts,
            "judge_preflight_timeouts": judge.preflight_timeouts, "dm_preflight_timeouts": counter.dm_preflight_timeouts,
        })
    print(json.dumps({"report": str(args.output), "status": report["status"],
                      "interactions": len(report["steps"]), "error": report.get("error")}))
    return 0 if report["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
