"""Markdown rendering for the 题目标签与歧义批注 sheet."""
from __future__ import annotations

from typing import Any


def _join(values: list[str], empty: str = "—") -> str:
    return "、".join(values) if values else empty


def render_sheet(review: dict[str, Any]) -> str:
    facts = review["hard_facts"]
    counts = facts["counts"]
    output = review["model_output"]
    tags = {str(item["qid"]): item for item in output["tags"]}
    annotations = {str(item["qid"]): item for item in output["annotations"]}
    lines = [
        f"# 题目标签与歧义批注 · {review['case_id']}",
        "",
        f"- 复核编号：`{review['review_id']}`",
        f"- 状态：{review['status']}（阶段 {review['stage']}）",
        f"- 学科与年级：{facts['subject']} · {facts['grade']}（{facts['stage']}）",
        f"- 输入摘要：`{review['input_sha256'][:16]}`｜最终摘要：`{review['final_sha256'][:16]}`",
        f"- 门禁：{review['gate']['counts']['checks']} 项全过"
        if review["gate"]["passed"]
        else f"- 门禁：未通过（{', '.join(review['gate']['failed'])}）",
        "",
        "## 一、总览",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 题目 | {counts['questions']} |",
        f"| 候选知识点 | {counts['candidates']} |",
        f"| 已映射 / 未映射 | {counts['mapped_questions']} / {counts['unmapped_questions']} |",
        f"| 歧义线索 / 超纲线索 | {counts['ambiguity_flags']} / {counts['scope_flags']} |",
        f"| 需处理题（阻断 / 提醒） | {counts['flagged_questions']}"
        f"（{counts['blocking_questions']} / {counts['reminder_questions']}） |",
        f"| 标签覆盖率 | {counts['tag_coverage_rate']:.0%} |",
        f"| 难度分布 | {counts['by_difficulty']['基础']} 基础 /"
        f" {counts['by_difficulty']['中等']} 中等 / {counts['by_difficulty']['较难']} 较难 |",
        "",
        "## 二、知识点标签",
        "",
        "| 题号 | 题型 | 主标签 | 关联标签 | 难度 | 置信度 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for question in facts["questions"]:
        tag = tags.get(question["qid"], {})
        lines.append(
            f"| {question['qid']} | {question['type']} | {tag.get('primary_tag') or '待补录'}"
            f" | {_join([str(code) for code in tag.get('secondary_tags') or []])}"
            f" | {tag.get('difficulty', '—')} | {tag.get('confidence', '—')} |"
        )
    lines.extend(["", "## 三、歧义与超纲批注", ""])
    if annotations:
        lines.extend(
            [
                "| 题号 | 问题码 | 严重度 | 处理 | 建议 |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for question in facts["questions"]:
            annotation = annotations.get(question["qid"])
            if not annotation:
                continue
            codes = _join([str(code) for code in annotation["issue_codes"]])
            lines.append(
                f"| {question['qid']} | {codes} | {question['max_severity'] or '—'}"
                f" | {annotation['verdict']} | {annotation['suggestion']} |"
            )
    else:
        lines.append("本批未发现程序可测的歧义或超纲线索。")
    lines.extend(["", "## 四、标注理由", ""])
    for question in facts["questions"]:
        tag = tags.get(question["qid"], {})
        lines.append(f"- **{question['qid']}**：{tag.get('rationale', '—')}")
    lines.extend(["", "## 五、教研标注提示", ""])
    for item in output["checklist"]:
        lines.append(f"- `{item['tag_code']}`：{item['statement']}")
    lines.extend(
        [
            "",
            "## 六、综述",
            "",
            output["summary"],
            "",
            "## 七、来源与校验",
            "",
        ]
    )
    for source in review["source_refs"]:
        lines.append(f"- {source['name']} · {source['version']}")
    lines.append(
        f"- 输入摘要 `{review['input_sha256']}`｜硬事实 `{review['hard_facts_sha256'][:16]}`"
        f"｜原模型稿 `{review.get('original_output_sha256', '')[:16]}`"
        f"｜当前稿 `{review['model_output_sha256'][:16]}`"
        f"｜final `{review['final_sha256'][:16]}`"
    )
    if review.get("edited"):
        lines.append(
            f"- 本版本含人工对模型标签的调整（{len(review.get('edit_log') or [])} 条），"
            f"编辑终稿 `{review.get('edited_output_sha256', '')[:16]}`；"
            "门禁已从原模型稿重放并重跑。"
        )
    return "\n".join(lines)
