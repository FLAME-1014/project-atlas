# ATLAS · 本机验收记录

2026-11-24，Windows / PowerShell。仓库为 `D:\ycjd\project-atlas`，分支 `codex/atlas-harbor-town`，无提交。未推送或部署；模型和测试均未接入公网或真实 LLM。

## 已验收的批次

在 `backend` 运行 `uv run --locked python ..\scripts\acceptance.py`。创建全新库 `data/acceptance-final-20261124-182041-892123.sqlite3`，批次 `752aa3a5-c648-497b-b76d-311a1b826dc9`。单一实验 worker 逐个完成运行，验收时未同时运行 pytest、API 或浏览器测试。

| 复核项 | 实际值 |
|---|---:|
| 三种干预，每种 10 对（seed 2026–2035） | 30 对 |
| 状态为 completed，末 tick / horizon 均为 720 | 60 个运行 |
| 总模拟小时；含 T0 的快照 / 指标 | 43,200；43,260 |
| T0–T168 逐对摘要一致 | 30/30，每对 169 次比较 |
| 独立从事件重建现金、商店/供应商/准备金库存和消费，匹配每小时快照 | 1,196,875 条事件 |
| SQLite quick_check / foreign_key_check | ok / 无违规 |
| `pairs.csv` / `summary.csv` / `runs.csv` 数据行数 | 330 / 33 / 60 |

SQLite 主文件 1,067,347,968 字节。审计结束后使用 PowerShell `Get-FileHash -Algorithm SHA256` 独立复核，与 `report.json` 所记值相同：`7f7d3f7717677d097ea5473611de51f89958c915e1823b170839d9c314ef0d7d`。

后续发行版 smoke-test 曾因测试代码失误，以 `Runtime` 打开这个正式验收库，尝试添加 v1 `atlas_meta`。再次核查时主库 SHA-256 仍与审计记录相同，但同名 WAL 旁文件从完成验收时的 0 字节变成 28,872 字节，时间为 2026-11-25 10:05 CST。该 sidecar 未被 checkpoint、删除或回滚。该测试现已改用 `.cache/pytest-*` 临时库；Runtime 也新增拒绝打开既有 `acceptance*.sqlite3` 写入路径的保护。正式验收主文件及旁文件均予保留。

## 验收完成后的最终复测

按表中顺序，使用现成的锁定依赖运行。`UV_OFFLINE=1`、`OPENBLAS_NUM_THREADS=1`；缓存与临时目录位于仓库 `.cache/`。npm 离线，不下载浏览器。Playwright 自行启动 loopback 测试服务和独立新测试库，不使用任何验收库。

| 工作目录 | 命令 | 实际输出 |
|---|---|---|
| `backend` | `uv run --locked python -m pytest -q` | `69 passed in 93.74s` |
| `backend` | `uv run --locked ruff check src tests` | `All checks passed!` |
| `backend` | `uv run --locked python -m compileall -q src tests` | 无输出，退出 0 |
| `frontend` | `npm run build` | `tsc -b && vite build`，Vite 6.4.6，28 modules，`built in 577ms` |
| `frontend` | `npm run test:e2e` | 本机 Chrome，1 worker，桌面 4 项通过；390×844 3 项通过；移动完整长批次导出 1 项按设计跳过。`7 passed, 1 skipped (22.4s)` |

该复测在 v0.1.0 发行运维改动之后执行。另以临时 SQLite 验证真实 online backup、恢复读写及 SHA-256；另以新随机临时浏览器库实际下载一对完成批次的 CSV 和 JSON。Windows `scripts/start.ps1 -DevFrontend -WebPort 15174 -Database <.cache 临时库>` 的 loopback smoke test 返回 API `/healthz` `ok`/`0.1.0`、Vite 首页 HTTP 200，随后只停止该次启动的 API 与 Vite PID。

最终只读复核验收主文件 SHA-256 与报告记录相同。该库的 `-wal`/`-shm` sidecar 当前被保留；此前的 sidecar 写入已在上节如实记载，未对现场做 checkpoint、删除或回滚。

## 排除项与解释边界

首次新库 `data/acceptance-final-20261124-175604-836514.sqlite3` 在确认 41 个完整运行后，因快照重复 JSON 解码分配内存失败；该库保留，未续写或并入以上数据。修复移除逐小时写入的重复解析，降低 BLAS 私有内存，使用第二份全新库从零重跑。此前已有的验收库及其旁文件均保留。

均值和样本 SD 基于 T720 的干预减基线差值，不是显著性检验。短期冲击结束后末值相同，不等于冲击期间没有差异。该模型没有现实社会校准。
