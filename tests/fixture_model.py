"""Build a gate-compliant model answer from program facts (synthetic fixtures only).

The fixture behaves like a careful annotator: it stays inside the candidate pool,
mirrors every program-owned code and difficulty band, and deliberately picks the
second eligible tag on the two tied questions to show the model decision is what
lands in the sheet.
"""
from __future__ import annotations

from typing import Any

from question_tagging.domain.spec import KNOWLEDGE_MAP

TIED_CHOICE = {"Q05": 1, "Q11": 1}

NAMES = {node["code"]: node["name"] for nodes in KNOWLEDGE_MAP.values() for node in nodes}

SUGGESTIONS = {
    "Q-AMB-KEY-MULTI": "补充答案：单选题只保留一个正确选项标号，其余选项同步核对后回填。",
    "Q-AMB-KEY-MISSING": "补充答案：按选项标号补录唯一答案，并核对答案与解析结论一致。",
    "Q-AMB-OPTION-DUP": "调整选项：删除与同题重复的选项内容，确保每题选项互不重复。",
    "Q-AMB-OPTION-SHAPE": "调整选项：统一各选项的单位与表述长度，避免形式线索泄露答案。",
    "Q-AMB-NEG-CONFLICT": "修改题干：只保留一个设问方向，删除叠加的否定或除外表述。",
    "Q-SCOPE-GRADE": "标注超纲：本题涉及前置年级知识点，需换用本年级等价题或标注超纲。",
    "Q-SCOPE-STAGE": "标注超纲：知识点跨学段，需教研复核后替换为初中同类题。",
    "Q-SCOPE-EXT": "复核：拓展术语超出课标范围，需教研确认后补录标签或替换题干。",
}

CHECKLIST_TEXT = "{code}（{name}）标注时先看题干主体概念，选项中的同族术语只作关联考点登记。"


def _rationale(question: dict[str, Any]) -> str:
    qid = question["qid"]
    if not question["candidates"]:
        prefix = question["stem"][:6]
        return (
            f"{qid} 题干“{prefix}”指向课标外拓展内容，标签体系没有对应节点，"
            "先按拓展线索挂起，待教研补录标签后再正式标注。"
        )
    primary = question["eligible"][TIED_CHOICE.get(qid, 0) % len(question["eligible"])]
    name = NAMES[primary]
    terms = "、".join(question["candidates"][0]["hit_terms"][:3])
    return (
        f"{qid} 题干与选项出现{terms}，主体考查{name}，"
        f"同题其余候选仅为关联考点，按主标签{name}归档。"
    )


def _suggestion(question: dict[str, Any]) -> str:
    texts = []
    for code in question["issue_codes"]:
        if code not in SUGGESTIONS:
            raise KeyError(f"fixture missing suggestion for {code}")
        texts.append(SUGGESTIONS[code])
    return "".join(texts)


def build_output(facts: dict[str, Any]) -> dict[str, Any]:
    tags = []
    annotations = []
    for question in facts["questions"]:
        eligible = question["eligible"]
        primary = eligible[TIED_CHOICE.get(question["qid"], 0) % len(eligible)] if eligible else ""
        tags.append(
            {
                "qid": question["qid"],
                "primary_tag": primary,
                "secondary_tags": [code for code in question["high_link"] if code != primary],
                "confidence": "高" if len(eligible) == 1 else "中",
                "difficulty": question["difficulty"],
                "rationale": _rationale(question),
            }
        )
        if question["issue_codes"]:
            annotations.append(
                {
                    "qid": question["qid"],
                    "issue_codes": list(question["issue_codes"]),
                    "verdict": question["required_verdict"],
                    "suggestion": _suggestion(question),
                    "evidence_refs": list(question["evidence_anchors"]),
                }
            )
    counts = facts["counts"]
    summary = (
        f"本批 {counts['questions']} 道题共生成 {counts['candidates']} 个候选知识点，"
        f"其中 {counts['mapped_questions']} 道映射到标签体系，"
        f"{counts['unmapped_questions']} 道待补录。"
        f"程序测出歧义线索 {counts['ambiguity_flags']} 处、"
        f"疑似超纲线索 {counts['scope_flags']} 处，"
        f"需处理 {counts['flagged_questions']} 道，阻断级 {counts['blocking_questions']} 道，"
        f"提醒级 {counts['reminder_questions']} 道。主标签一律在候选分不低于下限的节点内选择，"
        "并列候选按题干主体概念定档，其余相关节点登记为关联考点，难度档位沿用程序测算结果，"
        "批注只给可执行处理动作，不做面向学生的讲解。"
    )
    used = sorted({item["primary_tag"] for item in tags if item["primary_tag"]})
    checklist = [
        {"tag_code": code, "statement": CHECKLIST_TEXT.format(code=code, name=NAMES[code])}
        for code in used
    ]
    return {"summary": summary, "tags": tags, "annotations": annotations, "checklist": checklist}
