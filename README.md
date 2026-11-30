# Project ATLAS · Harbor Town / 云港镇

ATLAS 是一个本机运行、确定性优先的社会仿真实验平台。首个世界是一座三分区、50 人、9 家商店的小镇，1 tick 表示一个模拟小时。规则引擎负责裁定居民行动、位置、时间、资金、库存和事件；人工智能不是现实世界数据来源。首期**不调用任何 LLM，不接外部服务，也不假装能预测现实社会**。

## Windows Quickstart

需要 Node.js 22 或更新的 LTS、npm、Python 3.12、Git 和 uv。推荐 Chrome 或 Edge 运行浏览器验收。请在仓库内启动 PowerShell：

推荐先运行发行版安装检查和安装：

```powershell
.\scripts\install.ps1 -CheckOnly
.\scripts\install.ps1
```

```powershell
# 一次性准备后端；uv sync 根据锁定文件安装 Python 依赖并建立 .venv
cd backend
uv sync --locked
cd ..

# 一次性准备前端
cd frontend
npm ci
cd ..

# 启动本机 API（新 PowerShell 窗口）
cd backend
uv run --locked uvicorn atlas.api:create_app --factory --host 127.0.0.1 --port 8765
```

```powershell
# 启动前端开发服务器（新 PowerShell 窗口，自动转发 API 到 127.0.0.1:8765）
cd frontend
npm run dev -- --host 127.0.0.1
```

打开 Vite 打印的本机网址。发布构建和服务后端：

```powershell
cd frontend
npm run build
cd ..\backend
uv run --locked uvicorn atlas.api:create_app --factory --host 127.0.0.1 --port 8765
```

也可以由发行版脚本同时启动 API 和前端；它只绑定 loopback，并把日志写到 `.cache\logs\`：

```powershell
.\scripts\start.ps1 -DevFrontend
```

停止时使用脚本输出的 PID。完整安装、恢复、备份和排障流程见 [`docs/OPERATIONS.md`](docs/OPERATIONS.md)。

后端生成的 `data/harbor-town.sqlite3` 位于工作区，属于忽略的本地数据。不要连接真实支付账户、添加 API Key 或向本地之外发布端口。

> **Release boundary:** v0.1.0 是本机单用户研究版；不提供认证、公网访问、多租户、真实 LLM、外部数据或现实预测。

## CLI

```powershell
cd backend

# 创建基线世界并推进 30 天；运行 ID、事件及每小时状态保存于 SQLite
uv run --locked atlas run --seed 2026 --max-ticks 720 --ticks 720 --events ..\data\harbor-town-seed-2026.jsonl

# 提交一项干预、10 对相同 seed（20 次运行）；启动本机 API 后执行
uv run --locked atlas experiment create --seed 2026 --replicates 10 --max-ticks 720 --treatments food_shortage

# 查看已保存的本地运行、状态和指定历史记录
uv run --locked atlas list
uv run --locked atlas status <run-id>
uv run --locked atlas experiment list
uv run --locked atlas experiment status <batch-id>
uv run --locked atlas run --seed 2026 --run-id <尚未完成的run-id> --max-ticks 720 --ticks 24

# 检查、checkpoint 和安全备份 SQLite（目标已存在时拒绝覆盖）
uv run --locked atlas db inspect --database ..\data\harbor-town.sqlite3
uv run --locked atlas db checkpoint --database ..\data\harbor-town.sqlite3
uv run --locked atlas db backup --database ..\data\harbor-town.sqlite3 ..\data\harbor-town-backup-20261125.sqlite3
```

实验 `create` 只入队；`list` 和 `status` 只观察，不启动 worker。启动或重启本机 API 后，唯一的写入者从最后提交的小时继续。单个世界使用 `--max-ticks` 指定运行上限，`--ticks` 只指定这次实际推进的小时数。

也可用模块入口：`uv run --locked python -m atlas.cli run --seed 2026 --max-ticks 720 --ticks 24`。CLI 调用与控制台相同的引擎和存档；JSONL 按 run 内游标分页导出全部事件。

## Town Console

- **现场观测：** 三个区域、与模型位置坐标一致的路网图、可达商店、50 名居民的个人经历与方向性关系，以及实际持久化的事件流。
- **研究台账：** 就业、需求、商品、价格及资金趋势；运行种子、运行状态和可浏览的历史时刻；配对实验进度、指标差值及离散程度。完整批次支持下载配对 CSV 与 JSON，未完成批次不提供结果导出。
- **运行控制：** 新建运行、单步或按天推进、暂停、恢复和停止。SSE 流使用持久游标支持断线恢复。
- **实验：** 显式提交后才启动，不会在安装或打开页面时默认跑探索配置。食物短缺将每店每次补货上限由 12 降为 4；另外两项为港区主路关闭和新商店进入。研究 REST 固定 720 小时。每项 10 对 = 20 个独立运行，三项共 60 个、43,200 模拟小时。逐对比较 T0–T168 的 169 个状态哈希；仅完整批次发布差值与样本 SD，只有一对时 SD 不适用。
- 界面不引用第三方 CDN、在线字体或外部地图数据。

## Verification

```powershell
# 在 backend\ 运行
uv run --locked python -m pytest -q
uv run --locked ruff check src tests
uv run --locked python -m compileall -q src tests

# 在 frontend\ 运行
npm ci
npm run build
npm run test:e2e
```

浏览器验收由 Playwright 启动本机 API，在独立临时库上加载已构建页面，使用本机 Chrome、桌面和 390px 视口，单 worker 执行。研究验收与浏览器验收分开：在 `backend` 运行 `uv run --locked python ..\scripts\acceptance.py` 会独占创建带时间戳的新库，串行完成 60 个运行并核对每份快照；不会打开旧验收库。结果位于 `experiments/acceptance-final-<timestamp>/`。

## System Boundaries

仿真固定为 50 人，配置 3 个区域、9 家开局商店与 6 类工作。工资从雇主已有现金中支付；交易按整数分扣款；商品来源是有库存和供货上限的真实供应商。库存不足、资金不足和不可达线路拒绝执行；不能凭空创造货币或商品。过度扩张的供应链、租金、迁徙、人口增减与开放式对话留待后续研究。

每个模拟小时先同步产生行动意图，再按明确的确定性优先规则处理资源冲突、路程与时间。情景记忆数量有限且关联事件来源；居民只能看见局部信息；关系变化需要由实际事件触发。种子、场景版本、规则、完整状态、事件、每小时采样和运行指标记录在 SQLite 中。恢复从最近已提交小时继续执行。

项目目的、ODD、完整系统架构、世界约束和居民模型见 [`docs/`](docs/)。共享接口约束见 [`docs/CONTRACT.md`](docs/CONTRACT.md)，可编辑场景见 [`scenarios/harbor_town_v001/scenario.json`](scenarios/harbor_town_v001/scenario.json)，实验配置见 [`experiments/`](experiments/)。
