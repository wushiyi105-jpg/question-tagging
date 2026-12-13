# 题库标注 (question-tagging)

面向题库运营，非学生. This repository is an independent task tool for the "教育/培训" domain, not a generic chat wrapper.

## Stage

Stage B delivered. The program computes the candidate knowledge-point pool, the score floor, the
ambiguity and out-of-scope clues, and the difficulty band. The runtime model picks the primary tag
inside that pool and writes the annotations; seven gate families (18 checks) verify schema,
coverage, consistency, evidence, actionability, references and the ban on masking defects.

## Core model task

> 结合题干解析选择知识点标签并指出歧义或疑似超纲依据

Formal artifact: 题目标签与歧义批注

Amounts, ratios, thresholds and eligibility are computed by code first and cannot be rewritten by
the model. Missing model configuration, timeouts, invalid output, gate failures and unknown
references keep an explicit failure state; they never fabricate success.

## Gates

| Family | Checks |
| --- | --- |
| G1 structure | summary length, tag/annotation shapes, rationale and suggestion lengths, enums |
| G2 coverage | tags cover all questions, annotations cover every flagged question, checklist covers used tags |
| G3 consistency | primary tag inside the eligible pool, secondary tags equal the high-link set minus primary, codes/verdicts/difficulty equal program facts |
| G4 evidence | rationale cites hit terms, anchors match exactly, numerals are traceable to the same question |
| G5 actionability | every suggestion carries an executable action word |
| G6 references | every tag code resolves in the taxonomy |
| G7 ban | no answer-key edits, deletion, skip-review or ignore-out-of-scope workarounds |

## Sample

14 synthetic questions, 19 candidates, 13 mapped and 1 pending, 7 ambiguity and 3 out-of-scope
clues, 9 questions flagged (5 blocking / 4 reminder), tag coverage 92.86%.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m question_tagging intake --input examples/question-tagging-case.json --out draft.json
export LLM_BASE_URL=... LLM_MODEL=...
python -m question_tagging run --input examples/question-tagging-case.json --out review.json
uvicorn question_tagging.iface.web:app --reload
```

## Author

Everett Lancaster · GitHub @wuEverett Lancaster105-jpg · MarioBaber@outlook.com
