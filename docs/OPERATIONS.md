# ATLAS 本机运维手册

ATLAS v0.1.0 是 Windows 本机单用户程序。默认只绑定 `127.0.0.1`，不提供认证、远程访问或多租户隔离。

## 安装

```powershell
.\scripts\install.ps1
```

只检查机器而不改文件：

```powershell
.\scripts\install.ps1 -CheckOnly
```

需要 Python 3.12、uv、Node.js 22+、npm；浏览器验收另外需要本机 Chrome 或 Edge。

## 启动和停止

```powershell
.\scripts\start.ps1 -DevFrontend
```

API 默认是 `http://127.0.0.1:8765`。生产模式由 API 直接托管 `frontend/dist`，网址是 `http://127.0.0.1:8765`；开发模式额外启动 Vite，网址是 `http://127.0.0.1:5173`。脚本把日志写入 `.cache\logs\`，只输出已启动的服务 PID。停止时使用输出的 PID：

```powershell
..\scripts\stop.ps1 -ProcessIds <api-pid>,<vite-pid>
```

生产模式只传 API PID。停止脚本会结束对应进程树，避免 Python/Node launcher 留下后台 worker。

脚本拒绝非 loopback 绑定。自定义数据库通过 `-Database`，或 API 进程使用 `ATLAS_DB`；不要把数据库指向已有验收库做交互写入。

## 检查、checkpoint 和备份

```powershell
cd backend
uv run --locked atlas db inspect --database ..\data\harbor-town.sqlite3
uv run --locked atlas db checkpoint --database ..\data\harbor-town.sqlite3
uv run --locked atlas db backup --database ..\data\harbor-town.sqlite3 ..\data\harbor-town-backup-20261125.sqlite3
cd ..
```

`atlas db inspect` 打开现存数据库时保持严格只读，不会自动创建路径、写入 metadata 或迁移 schema。只有 ATLAS Runtime 打开一份经完整表集核验的旧格式数据库时，才会在其启动阶段写入当前 metadata。未来/未知 schema 会在修改数据库前失败。

`inspect` 检查 SQLite `quick_check`、外键、版本元数据、run/batch 数量、主库和 WAL 字节数。`checkpoint` 使用 passive WAL checkpoint，不会删除或覆盖数据库。`backup` 使用 SQLite online backup API，目标已存在时失败，完成后输出字节数和 SHA-256。

推荐流程：停止 API/worker → `checkpoint` → `backup` → 对备份再次 `inspect`。不要直接复制正在写入的 `.sqlite3-wal`。

## 恢复和保留

恢复时先停止所有 API、实验 worker 和 CLI 进程，把原数据库目录改名为人工可识别的归档名，再将备份复制为新的工作数据库；不要覆盖原文件：

```powershell
Copy-Item -LiteralPath .\data\harbor-town-backup-20251125.sqlite3 `
  -Destination .\data\harbor-town-recovered.sqlite3 -ErrorAction Stop
cd backend
uv run --locked atlas db inspect --database ..\data\harbor-town-recovered.sqlite3
```

只在 `quick_check=ok` 且 `foreign_key_violations=[]` 时继续启动。`data\acceptance*.sqlite3` 和 `experiments\acceptance-final-*` 是验收证据，应只读归档；不要删除、覆盖或作为默认数据库。

1 GB 级数据库是长期验收产物。发布包不应复制全部验收库；保留对应 `SUMMARY.md`、CSV、JSON、`VERIFICATION.md` 和 SHA-256，数据库放在独立归档盘。

## 常见排障

- `simulation writer is busy`：另一个 API/worker 正在写入；先用 `atlas db inspect` 确认状态，不要删除 `.writer.lock`。
- API 返回 `409`：运行已完成、停止、失败，或由实验批次托管；通过批次 API 查询，不要手动推进实验 run。
- 页面显示正在重连：确认 API 的 `healthz` 返回 `200`，然后检查 `.cache\logs\api.log`。
- 备份目标已存在：选一个新的带时间戳路径；命令设计为拒绝覆盖。
- 进程异常退出：重新启动 API；持久化批次会从最后提交 tick 继续，已完成 run 不会重复执行。

## 发布边界

v0.1.0 不接入真实 LLM、外部数据、支付、公网、认证或多用户任务。模型结果是确定性合成实验结果，不是现实预测。
