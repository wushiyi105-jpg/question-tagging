"""Seven gate families (18 checks) for question-tagging output.

The gates own everything the prompt owns: schema, coverage, consistency with the
program facts, evidence traceability, numeral traceability, resolvable
references and the ban on masking defects by changing answer keys or skipping
review.
"""
from __future__ import annotations

import re
from typing import Any

from question_tagging.domain.spec import (
    ACTIONS,
    CONFIDENCES,
    DIFFICULTIES,
    KNOWLEDGE_MAP,
    MASK_PHRASES,
    RATIONALE_MAX,
    RATIONALE_MIN,
    STATEMENT_MAX,
    STATEMENT_MIN,
    SUGGESTION_MAX,
    SUGGESTION_MIN,
    SUMMARY_MAX,
    SUMMARY_MIN,
)

DIGITS = re.compile(r"\d+")
TAG_KEYS = {"qid", "primary_tag", "secondary_tags", "confidence", "difficulty", "rationale"}
ANNOTATION_KEYS = {"qid", "issue_codes", "verdict", "suggestion", "evidence_refs"}
CHECKLIST_KEYS = {"tag_code", "statement"}
TAXONOMY_CODES = {node["code"] for nodes in KNOWLEDGE_MAP.values() for node in nodes}


class GateRejected(RuntimeError):
    """Raised when the model answer fails one or more gates."""

    def __init__(self, report: dict[str, Any]) -> None:
        failed = ", ".join(item["id"] for item in report["checks"] if not item["ok"])
        super().__init__(f"门禁未通过：{failed}")
        self.report = report


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_text_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _check(checks: list[dict[str, Any]], cid: str, family: str, name: str, ok: bool,
           detail: str) -> None:
    checks.append(
        {"id": cid, "family": family, "name": name, "ok": bool(ok), "detail": detail}
    )


def _shape(items: Any, keys: set[str]) -> bool:
    if not isinstance(items, list) or not items:
        return False
    for item in items:
        if not isinstance(item, dict) or set(item) != keys:
            return False
    return True


def _texts(tags: list[dict[str, Any]], annotations: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(qid, text) pairs for every model-written prose field."""
    pairs: list[tuple[str, str]] = []
    for item in tags:
        if isinstance(item, dict):
            pairs.append((str(item.get("qid") or ""), str(item.get("rationale") or "")))
    for item in annotations:
        if isinstance(item, dict):
            pairs.append((str(item.get("qid") or ""), str(item.get("suggestion") or "")))
    return pairs


def check_output(output: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    questions = {item["qid"]: item for item in facts["questions"]}
    tags: list[dict[str, Any]] = output["tags"]
    annotations: list[dict[str, Any]] = output["annotations"]
    checklist: list[dict[str, Any]] = output["checklist"]
    summary = output["summary"]
    checks: list[dict[str, Any]] = []

    # G1 结构
    _check(checks, "G1-1", "结构", "综述长度", SUMMARY_MIN <= len(summary) <= SUMMARY_MAX,
           f"summary_len={len(summary)}")
    tags_shape = (
        _shape(tags, TAG_KEYS)
        and all(
            _is_text(item["qid"])
            and isinstance(item["primary_tag"], str)
            and _is_text_list(item["secondary_tags"])
            for item in tags
        )
    )
    _check(checks, "G1-2", "结构", "tags 字段形状", tags_shape, f"tags={len(tags)}")
    bad_rationale = [
        str(item.get("qid")) for item in tags
        if not _is_text(item.get("rationale"))
        or not RATIONALE_MIN <= len(str(item.get("rationale"))) <= RATIONALE_MAX
    ]
    _check(checks, "G1-3", "结构", "理由长度", not bad_rationale, f"bad={bad_rationale}")
    annotations_shape = (
        _shape(annotations, ANNOTATION_KEYS)
        and all(
            _is_text(item["qid"])
            and _is_text_list(item["issue_codes"])
            and _is_text(item["verdict"])
            and _is_text_list(item["evidence_refs"])
            for item in annotations
        )
    )
    _check(checks, "G1-4", "结构", "annotations 字段形状", annotations_shape,
           f"annotations={len(annotations)}")
    bad_suggestion = [
        str(item.get("qid")) for item in annotations
        if not _is_text(item.get("suggestion"))
        or not SUGGESTION_MIN <= len(str(item.get("suggestion"))) <= SUGGESTION_MAX
    ]
    _check(checks, "G1-5", "结构", "建议长度", not bad_suggestion, f"bad={bad_suggestion}")
    enums_ok = all(
        item.get("confidence") in CONFIDENCES and item.get("difficulty") in DIFFICULTIES
        for item in tags
    ) and _shape(checklist, CHECKLIST_KEYS) and all(
        _is_text(item.get("tag_code"))
        and _is_text(item.get("statement"))
        and STATEMENT_MIN <= len(str(item.get("statement"))) <= STATEMENT_MAX
        for item in checklist
    )
    _check(checks, "G1-6", "结构", "枚举与清单字段", enums_ok, f"checklist={len(checklist)}")

    # G2 覆盖
    tag_qids = [str(item.get("qid")) for item in tags]
    cover_tags = len(tag_qids) == len(questions) and set(tag_qids) == set(questions)
    _check(checks, "G2-1", "覆盖", "标签覆盖全部题目", cover_tags,
           f"tags={len(tag_qids)} questions={len(questions)}")
    flagged = sorted(qid for qid, item in questions.items() if item["issue_codes"])
    annotation_qids = [str(item.get("qid")) for item in annotations]
    cover_annotations = sorted(annotation_qids) == flagged and len(annotation_qids) == len(flagged)
    _check(checks, "G2-2", "覆盖", "批注覆盖全部标记题", cover_annotations,
           f"annotations={len(annotation_qids)} flagged={len(flagged)}")
    used = sorted({str(item.get("primary_tag")) for item in tags if item.get("primary_tag")})
    listed = sorted({str(item.get("tag_code")) for item in checklist})
    cover_checklist = bool(used) and used == listed
    _check(checks, "G2-3", "覆盖", "清单覆盖已用主标签", cover_checklist,
           f"used={len(used)} listed={len(listed)}")

    # G3 一致
    bad_primary: list[str] = []
    for item in tags:
        qid = str(item.get("qid"))
        question = questions.get(qid)
        if question is None:
            bad_primary.append(f"{qid}:unknown")
            continue
        primary = str(item.get("primary_tag") or "")
        secondary = [str(code) for code in item.get("secondary_tags") or []]
        expected_secondary = [code for code in question["high_link"] if code != primary]
        if question["candidates"]:
            if primary not in question["eligible"]:
                bad_primary.append(f"{qid}:primary")
            if len(secondary) > 4 or secondary != expected_secondary:
                bad_primary.append(f"{qid}:secondary")
        elif primary or secondary:
            bad_primary.append(f"{qid}:unmapped")
    _check(checks, "G3-1", "一致", "主标签与关联标签合规", not bad_primary,
           f"bad={bad_primary}")

    bad_issue: list[str] = []
    for item in annotations:
        qid = str(item.get("qid"))
        question = questions.get(qid)
        if question is None:
            bad_issue.append(f"{qid}:unknown")
            continue
        if sorted(str(code) for code in item.get("issue_codes") or []) != question["issue_codes"]:
            bad_issue.append(f"{qid}:codes")
        if item.get("verdict") != question["required_verdict"]:
            bad_issue.append(f"{qid}:verdict")
    _check(checks, "G3-2", "一致", "问题码与处理结论一致", not bad_issue, f"bad={bad_issue}")

    bad_difficulty = [
        str(item.get("qid")) for item in tags
        if questions.get(str(item.get("qid"))) is not None
        and item.get("difficulty") != questions[str(item.get("qid"))]["difficulty"]
    ]
    _check(checks, "G3-3", "一致", "难度档位一致", not bad_difficulty,
           f"bad={bad_difficulty}")

    # G4 证据
    bad_evidence: list[str] = []
    for item in tags:
        qid = str(item.get("qid"))
        question = questions.get(qid)
        if question is None:
            continue
        rationale = str(item.get("rationale") or "")
        if qid not in rationale:
            bad_evidence.append(f"{qid}:qid")
            continue
        if question["candidates"]:
            terms = [term for cand in question["candidates"] for term in cand["hit_terms"]]
            if not any(term in rationale for term in terms):
                bad_evidence.append(f"{qid}:term")
        else:
            prefix = question["stem"][:6]
            if prefix and prefix not in rationale:
                bad_evidence.append(f"{qid}:prefix")
    _check(checks, "G4-1", "证据", "理由可回溯命中词", not bad_evidence,
           f"bad={bad_evidence}")

    bad_anchor = [
        str(item.get("qid")) for item in annotations
        if questions.get(str(item.get("qid"))) is not None
        and sorted(str(anchor) for anchor in item.get("evidence_refs") or [])
        != questions[str(item.get("qid"))]["evidence_anchors"]
    ]
    _check(checks, "G4-2", "证据", "证据锚点完全一致", not bad_anchor, f"bad={bad_anchor}")

    bad_numbers: list[str] = []
    for qid, text in _texts(tags, annotations):
        question = questions.get(qid)
        if question is None:
            continue
        allowed = set(question["numerals"])
        leaked = [value for value in DIGITS.findall(text) if value not in allowed]
        if leaked:
            bad_numbers.append(f"{qid}:{leaked}")
    _check(checks, "G4-3", "证据", "数字可回溯本题", not bad_numbers, f"bad={bad_numbers}")

    # G5 可执行
    bad_action = [
        str(item.get("qid")) for item in annotations
        if not any(word in str(item.get("suggestion") or "") for word in ACTIONS)
    ]
    _check(checks, "G5-1", "可执行", "建议含动作词", not bad_action, f"bad={bad_action}")

    # G6 引用
    unknown: list[str] = []
    for item in tags:
        codes = [str(item.get("primary_tag") or "")] + [
            str(code) for code in item.get("secondary_tags") or []
        ]
        unknown.extend(code for code in codes if code and code not in TAXONOMY_CODES)
    _check(checks, "G6-1", "引用", "标签编码可解析", not unknown, f"unknown={unknown}")

    # G7 禁用
    masked = [
        qid for qid, text in _texts(tags, annotations)
        if any(phrase in text for phrase in MASK_PHRASES)
    ]
    _check(checks, "G7-1", "禁用", "禁止掩盖缺陷", not masked, f"masked={masked}")

    failed = [item["id"] for item in checks if not item["ok"]]
    return {
        "passed": not failed,
        "checks": checks,
        "failed": failed,
        "counts": {"checks": len(checks), "failed": len(failed)},
    }


def require_pass(report: dict[str, Any]) -> None:
    if not report["passed"]:
        raise GateRejected(report)


__all__ = ["GateRejected", "check_output", "require_pass"]
