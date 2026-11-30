# Changelog

## 0.1.0 — 2026-11-25

本地单用户研究版首个可交付基线。

- SQLite 单写入者、可恢复 tick、配对实验和真实事件流。
- 研究 REST 固定 720 tick；实验报告只发布完整配对结果。
- 增加 `atlas db inspect|checkpoint|backup` 运维命令。
- 增加 Windows 安装、启动和备份脚本。
- 完成 60-run 离线验收：60/60 runs、30/30 前期配对一致、逐快照守恒审计通过。

## Unreleased

- 后续版本继续保持本机、离线、无 LLM 的边界，除非另行批准产品范围。
