# Harbor Town · 系统架构

## Run model

采用本机模块化单体。Python `atlas.engine.Engine` 是 Mesa 支撑、可 seed 重现的纯仿真决策边界；`Runtime` 用 SQLite 原子保存逐小时输入状态、结果、事件、指标、游标、计时和冻结配置；`ExperimentCoordinator` 是在同一个数据库里可中断、可恢复的种子配对执行队列；FastAPI 是唯一 API 访问面；React/Vite 前端经类型化 REST 请求与可恢复 SSE 读取同一运行。

浏览器不自行计算或猜测世界状态；关闭视图不停止服务器运行。每个数据库只有一把 `<db>.writer.lock`。自动运行或实验领取时非阻塞持锁到任务结束；同一个 Runtime 只有持有对应身份令牌的调用能写。owner 用短 SQLite `BEGIN IMMEDIATE` 事务提交小时，不会再取文件锁。手动单步则先取同一文件锁，再打开小时事务，提交或回滚后释放；并发手动单步排队，遇到活跃调度 owner 直接返回 busy。其他 Runtime 可读、不能暂停或抢占；空队列只读轮询。批次的稳定 run ID 和 `next_index` 支持小时已提交而任务尚未确认时的恢复；正常关闭只归还本批次。

## HTTP boundaries

本机仅监听 `127.0.0.1:8765`。版本化路径为 `/api/v1`。Pydantic 禁止未经声明的输入字段，界面通过白名单处理分区、进度及居民行动。SSE 为单向 `text/event-stream`，按 durable global stream cursor 顺序提供 `run_id`、小时、事件范围和 hash；断线使用 `Last-Event-ID` 或 `after` 精确恢复。API 请求不提供任意文件路径、不接受用户 SQL/代码，也不连接可选模型或网络工具。

## Persistence

SQLite 是唯一权威运行存储；configuration payload 按配置 hash 在 manifest 与 snapshot 分离，快照压缩且保留每小时版本供精确时间旅行。实验预先提交全部配对 run ID 与 job 中心游标，进程重启后只要仍被提交，继续执行当前持久化 run；已完成配对不会重跑。读取状态/场景也不会推进时间。单机 WAL 允许读取和一个写入事务并发，进程锁确保浏览器/API 唯一控制写入。

## Randomness and replay

居民人工意图是类型化的数据，不执行代码。初始居民和每个 `tick/purpose/agent` 使用稳定的 Blake2 派生可复现子随机源。snapshot 包括完整的 world continuation state、场景版本和实际配置。测试从任意已提交 tick 载入 snapshot 并与不中断对照继续运行，对比所有后续哈希。实验干预从规定开始小时生效，处理组与控制组逐小时做哈希配对。

## Security and operations

项目不是面向公网的多用户服务；默认绑定 loopback，不允许跨域开发环境滥配，通过本机文件系统保存忽略的 SQLite。本机 Python wheels/npm lockfile 均可重复安装；前端由离线构建产物托管，不依赖外部 CDN/浏览器数据源。日志限于真实运行异常和已提交结果，密钥不会被记录。SQLite 异常必须保留调用栈并报告失败，而不是伪造完成状态。

v0.1.0 的 operator surface 是 `atlas db inspect|checkpoint|backup` 和 `scripts/install.ps1`, `scripts/start.ps1`, `scripts/backup.ps1`。安装脚本使用锁定依赖；启动脚本只允许 loopback；备份通过 SQLite online backup API 并拒绝覆盖已有目标。数据库元数据记录 schema/application 版本，WAL checkpoint 和恢复流程见 `docs/OPERATIONS.md`。

## Source map

- `backend/src/atlas/engine.py`: Mesa agents、规则、动作验证、事件与 state views。
- `backend/src/atlas/runtime.py`: SQLite、可恢复 tick、status、历史、事件和 SSE 通知。
- `backend/src/atlas/experiments.py`: 持久化配对运行、任务续跑和统计。
- `backend/src/atlas/api.py`: FastAPI 本机服务、Pydantic、SSE、静态站点。
- `backend/src/atlas/cli.py`: 与 API 共用存储与引擎的真实命令行。
- `frontend/src`: 双模式研究/观察控制台。
