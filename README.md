# 题库标注

面向题库运营，非学生。本仓从「教育/培训」场景的独立任务出发，不做通用聊天壳。

## 当前阶段

阶段 C 已交付：运行时模型先查只读证据、再在候选池内选定主标签并逐题写歧义与疑似超纲批注；
输出经七类门禁 18 项复核后落库，可导出 markdown 批注稿并确认定稿。七页可访问界面、BYOK 设置与确认重放已齐备。

## 核心模型任务

> 结合题干解析选择知识点标签并指出歧义或疑似超纲依据

正式产物：题目标签与歧义批注

## 程序先算、模型再判

程序负责（模型不得改写）：

- 候选知识点与分值：词表逐词扫描（NFKC + 小写 + 长词优先不重叠），题干命中记 2 分、选项命中记 1 分；
- 主标签下限：候选最高分的 70%，只有达到下限的节点才是可选主标签；高关联下限 40%，用于关联标签；
- 歧义线索：单选多答案、答案缺失或越界、选项重复、选项形式不一致（单位混用 / 长度极差）、设问方向冲突；
- 疑似超纲：知识点学段不符、知识点首次出现年级晚于本题年级、题干出现课标外拓展术语；
- 难度档位：选项数、题干长度、候选数、是否含数字、线索数加权分档（<3.3 基础 / <4.2 中等 / 其余较难）；
- 每条线索的证据锚点（如 `Q12:Q-SCOPE-GRADE`）与要求处理结论（阻断→需修改，提醒→建议复核）。

模型负责：在可选池内挑主标签、写 20-160 字理由（必须引用命中词或题干开头）、写可执行处理建议、
为用到的每个主标签写一条教研提示。

## 七类门禁 18 项

| 族 | 检查 |
| --- | --- |
| 结构 G1 | 综述长度、tags 形状、理由长度、批注形状、建议长度、枚举与清单字段 |
| 覆盖 G2 | 标签覆盖全部题目、批注覆盖全部标记题、清单覆盖已用主标签 |
| 一致 G3 | 主标签在可选池内且关联标签等于高关联候选去主标签、问题码与处理结论等于程序、难度档位等于程序 |
| 证据 G4 | 理由可回溯命中词（无候选题回溯题干前缀）、证据锚点完全一致、数字只引用本题 |
| 可执行 G5 | 建议必须含动作词（修改题干 / 调整选项 / 补充答案 / 标注超纲 / 复核 / 替换 / 补录 / 拆分） |
| 引用 G6 | 标签编码必须在标签体系内可解析 |
| 禁用 G7 | 禁止改答案键、删题、标为不考、跳过审核、忽略超纲等掩盖手法 |

## 合成样例结果

`examples/question-tagging-case.json`：14 道题 / 19 个候选，13 道映射、1 道待补录，
歧义线索 7 处、疑似超纲 3 处，需处理 9 道（阻断 5 / 提醒 4），标签覆盖率 92.86%，
难度 4 基础 / 7 中等 / 3 较难；门禁 18 项全过。

## 四能力与证据规划

- 判断：逐题给出主标签、信心、难度与处理结论；必须与程序候选池、问题码与档位一致。
- 解释：20–160 字理由，引用本题命中词与题号。
- 生成：为被标记的题写 20–160 字可执行处理建议，为用到的每个主标签写 20–120 字教研提示。
- 规划：tool-or-final，最多 5 步，final 前必须至少一次成功工具；final 直接走同一套 18 项门禁。

七个只读工具：`tagging_overview`、`question_detail`、`candidate_detail`、`flag_detail`、
`severity_detail`、`difficulty_detail`、`source_lookup`；每条 observation 带 SHA-256，
确认时逐工具重算并比对内容与摘要。

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m question_tagging intake --input examples/question-tagging-case.json --out draft.json
export LLM_BASE_URL=... LLM_MODEL=...
python -m question_tagging run --input examples/question-tagging-case.json --out review.json
uvicorn question_tagging.iface.web:app --reload
```

- CLI：`intake / run / agent / show / export / revise / confirm / history / doctor`，
  以及 `settings-show / settings-set / settings-clear / settings-probe`；
  `revise --tags` 只换标签并重跑门禁，已确认版本不可再改。
- Web：七页 `/`、`/workbench`、`/detail/{id}`、`/method`、`/assistant`、`/settings`、`/about`；
  API `POST /intake`、`POST /reviews`、`POST /agent/reviews`、`GET /reviews`、`GET /reviews/{id}`、
  `GET /reviews/{id}/card`、`POST /reviews/{id}/edits`、`POST /reviews/{id}/confirm`、
  `GET /api/settings`、`POST /api/settings`、`POST /api/settings/probe`、
  `POST /api/settings/clear-key`、`GET /sample`、`GET /healthz`。
- BYOK：地址、模型与密钥存本机 SQLite 单行表；`QUESTION_TAGGING_SETTINGS_SECRET` 派生密钥，
  nonce 封印，界面只回末四位掩码；数据库配置优先于环境变量。
- SQLite 按 `(case_id, input_sha256)` upsert；标签调整会生成新的 `QT-` 复核编号。
- `python -m question_tagging doctor` 检查包版本、样例与模型配置状态。

## 输入样例

合成契约样例，结构：`case_id`、`title`、`context`、`facts.bank`（subject / grade / paper_type）、
`facts.questions[]`（qid / type / stem / options / answer）、`sources`。请勿当作真实业务记录。

## 目录

```text
question_tagging/
  domain/       spec 规则与标签体系、facts 硬事实、model 模型、gate 门禁、render 成稿、store、engine
  iface/        Typer CLI / FastAPI Web
  templates/    Web 工作台（载入样例 / 运行 / 标签调整 / 确认 / 清单 / 历史）
examples/       合成输入
docs/           商用标准、AI 能力边界、构建状态
tests/          facts / model / gate / flows / 契约测试
```

## 开发边界

- Python 3.10+；依赖用途与运行/开发区分见 `pyproject.toml`。
- 不在仓库内提交真实 Key；`.env.example` 仅列变量名。
- CI 用合成 OpenAI 兼容 HTTP 端点跑通真实模型路径，真实模型效果另行记录。
- 商用标准全文见 `docs/PRODUCT_STANDARD.md`，能力边界见 `docs/AI_CAPABILITIES.md`。

## 已知限制

- 只覆盖词表命中，无法识别暗示性表述、语境反讽或图片题；
- 标签体系为工程摘要（10 个节点），不替代教材目录；
- 选项形式线索只测单位与长度，不测语义对等；
- 无真实题库语料与教研评分，批注质量需人工复核。

## 作者

Everett Lancaster · GitHub @wuEverett Lancaster105-jpg · MarioBaber@outlook.com
