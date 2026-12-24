"""运行时内存优化回归测试：惰性向量依赖、Checkpointer 清理、llama-server 参数约束与怪物摘要缓存。"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DM_AGENT_SKIP_DOTENV", "1")
os.environ.setdefault("LANGGRAPH_CHECKPOINT_MODE", "memory")

from langchain_core.messages import AIMessage

from agent_tools import AgentToolService
from dm_engine import DMEngine
from models import MonsterTemplate
from rag_embeddings import Qwen3EmbeddingFunction
from rules_catalog import RuleCatalog
import storage
from test_helpers import DummyRAGEngine, StagedWriteThenChoiceModel, build_test_state


class MemoryOptimizationTests(unittest.TestCase):
    def test_lexical_mode_import_main_never_loads_torch_transformers_or_chromadb(self):
        code = (
            "import json, os, sys; "
            "os.environ['DM_AGENT_SKIP_DOTENV']='1'; "
            "os.environ['RAG_RETRIEVAL_MODE']='lexical'; "
            f"sys.path.insert(0, {str(ROOT / 'backend')!r}); "
            "import main; "
            "heavy = [m for m in ('torch', 'transformers', 'sentence_transformers', 'chromadb', 'onnxruntime') if m in sys.modules]; "
            "print(json.dumps({'heavy': heavy, 'backend': main.agent.rag_engine.backend}))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
        )
        import json
        payload = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["heavy"], [], f"Heavy vector/ML modules should not load in lexical mode: {payload['heavy']}")

    def test_dm_engine_prunes_completed_and_cancelled_checkpoint_threads(self):
        state = build_test_state(True)
        hero_id = state.active_character_id
        service = AgentToolService(DummyRAGEngine(), storage.MonsterStorage(), RuleCatalog())
        engine = DMEngine(DummyRAGEngine(), tool_service=service, enable_model=True, checkpoint_mode="memory")
        self.addCleanup(engine.close)

        # 1. Completed turn immediately prunes its checkpoint thread
        class SingleReply:
            def bind_tools(self, _tools): return self
            def bind(self, **_kw): return self
            def invoke(self, _msgs): return AIMessage(content="雾气弥漫在码头上。")

        engine._model = SingleReply()
        res = engine.run_turn(state, "我四处观察。")
        self.assertEqual(res.turn_status, "completed")
        self.assertEqual(len(engine._checkpointer.storage), 0)

        # 2. Paused turn keeps its checkpoint thread until resumed, then prunes it
        engine._model = StagedWriteThenChoiceModel(hero_id)
        paused = engine.run_turn(state, "我检查伤口。")
        self.assertEqual(paused.turn_status, "input_required")
        self.assertEqual(len(engine._checkpointer.storage), 1)

        resumed = engine.resume_turn(paused.game_state, "继续追赶")
        self.assertEqual(resumed.turn_status, "completed")
        self.assertEqual(len(engine._checkpointer.storage), 0)

    def test_llama_server_args_clamp_ubatch_and_force_single_parallel_slot(self):
        embedder = Qwen3EmbeddingFunction.__new__(Qwen3EmbeddingFunction)
        embedder.llama_server_path = "/usr/bin/llama-server"
        embedder.model_path = "/tmp/model.gguf"
        embedder.pooling = "last"
        embedder.host = "127.0.0.1"
        embedder.port = 8092
        embedder.context_size = 2048
        embedder.ubatch = 512
        embedder.n_batch = 1024
        embedder.device = "cuda"
        embedder.n_gpu_layers = 999

        args = embedder._build_server_args()
        self.assertIn("--parallel", args)
        self.assertEqual(args[args.index("--parallel") + 1], "1")
        self.assertEqual(args[args.index("-c") + 1], "2048")
        self.assertEqual(args[args.index("-ub") + 1], "512")
        self.assertEqual(args[args.index("-b") + 1], "1024")

    def test_monster_summary_cache_hits_and_invalidates_on_save(self):
        with tempfile.TemporaryDirectory(prefix="dm-monster-cache-") as tmp:
            with patch.object(storage, "MONSTER_DIR", tmp):
                store = storage.MonsterStorage()
                store.save_monster(MonsterTemplate(monster_id="goblin-a", name="地精甲", hp_max=7, ac=12))
                first = store.list_monster_summaries()
                self.assertEqual(len(first), 1)
                with patch.object(store, "_load_path", side_effect=AssertionError("should use summary cache")):
                    second = store.list_monster_summaries()
                self.assertEqual([m.monster_id for m in second], ["goblin-a"])

                # Saving a new monster invalidates cache
                store.save_monster(MonsterTemplate(monster_id="goblin-b", name="地精乙", hp_max=9, ac=13))
                third = store.list_monster_summaries()
                self.assertEqual(len(third), 2)


if __name__ == "__main__":
    unittest.main()
