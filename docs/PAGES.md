# 页面清单（7 页）

| 路径 | 页面 | 作用 |
| --- | --- | --- |
| `/` | 落地 | 定位、7 工具、5 步上限、18 门禁与四步流程 |
| `/workbench` | 工作台 | 载入/粘贴题库、先查证据再生成、规划轨迹、历史标签单 |
| `/detail/{review_id}` | 标签单详情 | 指标、结论、逐题标签、模型理由、程序标记、处理建议、教研清单、工具轨迹、摘要链 |
| `/method` | 标注方法 | 候选与问题码如何算、模型自由度、18 项门禁 |
| `/assistant` | 模型助手 | 7 个只读工具与一次真实 2 步规划形状 |
| `/settings` | BYOK | 地址/模型/密钥保存、探测、清除；只回末四位掩码 |
| `/about` | 可靠性 | 失败路径、确认重算与已知边界 |

## 截图

`docs/screenshots/` 下 9 张：桌面 landing / workbench / detail / method / assistant / settings / about，
移动 workbench / detail。桌面 1280、移动 390，均无横向溢出；移动详情按 5800px 截断。
截图来自合成规划服务（35744）与 uvicorn（35743），不是真实 Key。

## API

`POST /intake`、`POST /reviews`、`POST /agent/reviews`、`GET /reviews`、`GET /reviews/{id}`、
`GET /reviews/{id}/card`、`POST /reviews/{id}/edits`、`POST /reviews/{id}/confirm`、
`GET /api/settings`、`POST /api/settings`、`POST /api/settings/probe`、
`POST /api/settings/clear-key`、`GET /sample`、`GET /healthz`。
