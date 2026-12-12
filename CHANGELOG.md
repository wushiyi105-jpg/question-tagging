# Changelog

## 0.4.0 - 2026-12-12

- 阶段 C：新增 7 个只读证据工具与 tool-or-final 规划（最多 5 步、final 前必须有成功工具）；
- 新增确认重放（逐工具重算 observation 内容与 SHA、重跑 18 项门禁、校验摘要）；
- 新增 BYOK 单行 SQLite 设置（nonce 封印、末四位掩码、探测与清除）；
- Web 扩展为七页（落地 / 工作台 / 标签单详情 / 方法 / 模型助手 / 设置 / 可靠性），新增 `/agent/reviews` 与 `/api/settings`；
- CLI 新增 `agent` 与 `settings-show/set/clear/probe`；
- 新增 6 例 agent 测试，测试总数 49 → 55；版本统一 0.4.0。

## 0.2.0 - 2026-12-11

- 阶段 B：候选知识点池、歧义与疑似超纲线索、难度档位由程序先算，模型在池内选主标签并写批注；
- 七类门禁 18 项（结构 / 覆盖 / 一致 / 证据 / 可执行 / 引用 / 禁用）；
- CLI 补齐 run / show / export / revise / confirm / history / doctor，Web 补齐批注工作台与标签调整；
- SQLite 按 (case_id, input_sha256) upsert，标签调整生成新的 QT- 复核编号；
- 合成样例 14 题、19 候选、9 题需处理，双版本 12 步 CI 与合成证据断言。

## 0.1.0 - 2026-12-10

- 阶段 A 原创骨架、输入样例、契约测试与基础 CI。
