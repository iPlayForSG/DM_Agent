# DM_Agent

DM_Agent 是一个本地优先的 **D&D 5e 2024（《玩家手册 2024》&《怪物图鉴 2025》）** 单人跑团地下城主（DM）Agent 应用。项目由 FastAPI 后端、React/Vite 前端、LangGraph 主持循环与确定性本地规则引擎组成，将自由的中世纪奇幻桌面叙事与严格的 D&D 2024 数值/资源/动作经济结算解耦结合，支持电脑与同一局域网手机/平板跨端无缝游玩。

## 核心特性

### 1. 完整的 D&D 2024 角色构筑与局内里程碑升级
- **全目录 2024 建卡工作台**：覆盖《玩家手册 2024》12 个核心职业与 48 个子职业、10 个核心种族及血脉/先祖子选项（人类【博才多艺】额外起源专长与【技艺天赋】额外技能、精灵三血系与出神/抗魅惑、矮人【矮人刚毅】每级+1生命与【石中精妙】、半身人【好运】天然 1 自动重掷、侏儒【侏儒狡黠】精神三豁免优势与双血系、龙裔十龙血统吐息与飞翼、提夫林三类邪魔遗赠抗性与先天法术、歌利亚六类巨人先祖恩惠、兽人【激昂冲锋】与【坚韧不屈】归零锁 1 血、阿斯莫【治愈之手】与【天界启示】）、16 个出身背景、起源专长、40+ 项通用专长与 12 项传奇恩惠专长。
- **起始行装自动拆包与行商自购**：支持职业起始套组与金币自购双模式；7 类 PHB 2024 冒险套组开局或拾取时自动拆散为可独立消耗与结算的标准物品，人物性别与外貌/性格/执念卷宗自然融入 DM 叙事。
- **可视化里程碑升级与种族补选卷宗**：达成章节或重大剧情里程碑后解锁角色升级向导（支持固定均值或现场投掷生命骰、体质提升追溯增血、子职选择、属性提升/专长二选一、技能专精、法术学习/替换与玄奥秘法），并支持存量存档角色在局内一键补选或调整种族血脉特性。
- **全词条悬停速查**：技能、六维、状态、武器精通词条、种族特性、职业特性、专长与法术均配备纯中文虚线悬停规则卡片（悬停 1.5 秒自动固定）。

### 2. 严谨的 2024 / MM2025 战斗、法术、同行盟友与战争迷雾
- **2024 确定性战斗与动作经济**：完整实现 2024 无突袭轮机制（未察觉者先攻劣势、隐蔽者先攻优势）、多重攻击/额外攻击/轻型迅击同动作多段连击、怪物能力豁免与伤害/状态单步原子结算、受击自动专注体质豁免、短休/长休、2024 力竭等级（0–6 级，每级全 D20 `-2` 且移速 `-5` 尺）、2024 英雄激励与溢出自动转交同伴，以及全 D20 天然 20 大成功 / 天然 1 大失败剧情联动。
- **《怪物图鉴 2025》与模组专属人物模板**：内置标准中文 MM2025 怪物模板（精确同步 2025 生物类型变更，如天狗归怪兽、类地精归妖精、狗头人归龙类、豺狼人归邪魔）及预设冒险模组的专属具名 NPC/头目数据板，零延迟预取注入主持上下文；遭遇 XP 预算难度分级与自定义怪物 CR 估算算法移植自 5e.tools。
- **同行盟友、灵活装备微调与敌方战争迷雾**：严格区分阶段性随队的「同行盟友」（支持玩家/DM 控制权随时切换及防剧透实力隐藏 `conceal_stats`）与长期正式入队角色。所有怪物、NPC 与同行盟友均拥有权威物品栏，DM 可基于模板默认装备按人物身份与现场处境自由做风味武器升级（自动继承模板命中与伤害）、按处境减配或缴械；玩家界面仅公开己方与公开盟友的具体数值和背包，敌对/中立单位自动隐藏具体 HP/AC/六维与携带物，仅展示 D&D 2024 定性伤势（`完好 / 轻伤 / 浴血 / 垂危`），战后支持 `transfer_from_ref` 原子搜刮战利品。

### 3. 长流程活世界、272k 双层上下文压缩与高命中 KV Cache
- **幕后世界账本与无剧透编年史**：DM 跨回合维护私有世界档案（NPC 动机与态度、派系、地点、秘密、线索、反派推进时钟与任务）；玩家侧通过《战役编年史》与《战役见闻》查看已揭示信息与里程碑，收起态骰点账本自动防剧透隐藏暗骰存在与次数。
- **Coding-Agent 级双层上下文压缩**：统一按 `272k` Token 上下文窗口（约 80% `218k` 水位线）管理长战役历史——水位线以内保持 100% 逐字追加以最大化缓存命中；触达水位线时后台异步生成章内滚动交接摘要并保留最近原文窗口，章节完结时封存大章深度档案并按需在尾部动态召回；对话流内联显示 `剧情上下文已压缩` 分隔线，且基于 SHA-256 前缀签名完美兼容任意历史回合重写与回档。
- **KV Cache 前缀优化与实时 Token 计量**：采用「静态核心教条 → 准静态编年史与增量世界档案 → 块对齐追加历史 → 尾部实时战术与规则焦点」四层提示词布局，配合热驻留 CLI 会话（30 分钟空闲保活与增量世界差值推送），并在界面实时统计单轮与整局输入/输出/推理 Token 及缓存命中率。

### 4. 多模型档案管理与局域网手机端同步游玩
- **多渠道模型档案**：支持 `Codex CLI`（默认 `gpt-5.6-terra` / `high`）、`Antigravity CLI`（ACP 热驻留，支持 Gemini Neon / Carbon / Hydrogen / Helium 等）、`Claude Code CLI`、`Gemini CLI`、`OpenCode CLI` 以及 `OpenAI-compatible` 直连 API（DeepSeek、OpenAI、Google Gemini、OpenRouter、硅基流动、本地 Ollama/vLLM 等）的可视化新建、克隆、切换与过时档案删除。CLI 均在受限沙箱传输层运行，所有规则裁定与存档变更均由本地 LangGraph 工具原子接管。
- **跨端续连与长对话流畅分页**：对话界面默认渲染最近 5 轮并支持向上按 10 轮增量加载历史；服务端维护进行中回合（`in_flight_turn`）快照与原子写入锁，手机端切后台或刷新页面后可自动接回流式进度与最终落盘剧情。

## 目录结构

- `backend/`：FastAPI 服务、LangGraph DM 引擎、D&D 2024 确定性规则模块（建卡、种族、升级、法术、潜行、物品、休整、上下文压缩、玩家迷雾投影）、RAG 检索与测试套件。
- `frontend/`：React/Vite 前端应用（大厅建卡与行商工作台、跑团主舞台、角色与同行盟友面板、升级与种族起源卷宗弹窗、模型档案管理）。
- `tests/`：后端规则、建卡、升级、同行盟友、装备定制、KV Cache 与双层上下文压缩回归测试。

## 第三方来源

`backend/encounter_math.py` 的 XP 预算表、CR 统计表与 CR 折中算法移植自 [5e.tools](https://5e.tools) 开源工具集，只复制数值表和推导逻辑，不包含其 UI、渲染栈或正文内容；出处逐项记录在该模块头部。

`backend/utils/import_5etools_builder_options.py` 可从本地 5e.tools 数据目录增量补齐建卡目录中的物种、背景与起源专长（幂等追加，不改写已有条目）：

```powershell
cd backend
python utils/import_5etools_builder_options.py --source "E:/5e Tools/data" --dry-run
python utils/import_5etools_builder_options.py --source "E:/5e Tools/data"
```

## 本地数据

仓库不提交私有运行存档、D&D 原始规则书资料、模型缓存或向量库产物。完整本地运行时，以下目录由本地准备或由应用自动生成（已由 `.gitignore` 排除）：

- `backend/Game/`（跑团存档与回档快照）
- `backend/Characters/`（玩家角色卡名册）
- `backend/Documents/`（本地 D&D 5e 2024 原始资料）
- `backend/Knowledge/`（规范化词法语料与可选向量索引）
- `backend/data/spells.json`（本地法术数据）

`backend/Monsters/` 保存供 Agent 读取与实例化的标准中文《怪物图鉴 2025》模板，属于仓库内置资产；跑团途中由 DM 动态创建的自定义模板仅保存在对应游戏存档内，不污染全局模板库。

## 启动项目

Windows 下直接双击仓库根目录的 `start.cmd`；macOS / Linux 执行 `./start.sh`。启动脚本会自动拉起前后端、写入开发态代理配置并打开浏览器。前端默认监听 `0.0.0.0:5173` 并通过 Vite `/api` 代理转发后端请求，同一 Wi-Fi / 局域网下的手机或平板可直接访问终端输出的 `Frontend (Mobile): http://<本机局域网IP>:5173` 游玩（仅限本机访问可执行 `start.cmd -LocalOnly`）。

也可以手动启动：

```powershell
cd backend
python -m pip install -r requirements.txt
copy .env.example .env
python main.py
```

```powershell
cd frontend
npm install
npm run dev
```

API 密钥仅保存在本地环境文件或本机私有配置中，切勿提交到仓库；CLI 模式仅复用本机已登录的 CLI 会话，并在隔离配置目录中屏蔽外部全局 MCP 与无关技能，确保高速与纯净的 KV 缓存命中。

## RAG 知识库

RAG 默认采用 `backend/Knowledge/grep_corpus` 的标题感知确定性词法索引（零显存占用、毫秒级响应），同时配合内存级法术库与 MM2025/模组怪物模板零延迟精确预取。若需启用 Chroma/GGUF Embedding 向量检索，可在生成规范化语料后构建向量库并在 `backend/.env` 中设置 `RAG_RETRIEVAL_MODE=vector`（向量查询异常时自动平滑回退词法索引）：

```powershell
python backend/utils/normalize_rule_documents.py
```

可选构建 CUDA 向量索引：

```powershell
cd backend
$env:PYTHONNOUSERSITE="1"
$env:RAG_EMBEDDING_DEVICE="cuda"
python rag_ingest.py --reset
```

## 常用验证

后端字节码与单元测试（在仓库根目录执行）：

```powershell
python -m compileall backend
python -m unittest discover -s tests -v
```

前端单元测试、构建与代码检查：

```powershell
cd frontend
node --test src/*.test.mjs
npm run build
npm run lint
```
