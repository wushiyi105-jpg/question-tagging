"""Program-owned facts for question-tagging: candidates, ambiguity, scope, difficulty.

Everything the model must not decide is computed here: the candidate pool and
its score floor, the objective ambiguity codes, the out-of-scope codes with
their anchors, and the difficulty band.
"""
from __future__ import annotations

import re
from typing import Any

from question_tagging.domain.spec import (
    AMBIGUITY_RULES,
    DIFFICULTY_CUTS,
    EXTENSION_TERMS,
    KNOWLEDGE_MAP,
    NEGATION_WORDS,
    SCOPE_RULES,
    UNIT_TOKENS,
    grade_number,
    normalize,
    stage_of,
)

DIGITS = re.compile(r"\d+")


def _scan(text: str, terms: list[str]) -> list[tuple[str, int, int]]:
    """Longest-first non-overlapping scan so 能量释放 is not read as 能量."""
    occupied: list[tuple[int, int]] = []
    hits: list[tuple[str, int, int]] = []
    for term in sorted({term for term in terms if term}, key=len, reverse=True):
        start = text.find(term)
        while start != -1:
            end = start + len(term)
            clash = any(
                start < other_end and other_start < end for other_start, other_end in occupied
            )
            if not clash:
                occupied.append((start, end))
                hits.append((term, start, end))
            start = text.find(term, start + 1)
    hits.sort(key=lambda item: item[1])
    return hits


def _digits(text: str) -> list[str]:
    return DIGITS.findall(text)


def _band(score: float) -> str:
    low, high = DIFFICULTY_CUTS
    if score < low:
        return "基础"
    if score < high:
        return "中等"
    return "较难"


def _flag(code: str, detail: str, qid: str, table: dict[str, dict[str, str]]) -> dict[str, Any]:
    rule = table[code]
    return {
        "code": code,
        "name": rule["name"],
        "severity": rule["severity"],
        "rule_ref": rule["rule_ref"],
        "basis": rule["basis"],
        "detail": detail,
        "anchor": f"{qid}:{code}",
    }


def _ambiguity(
    question: dict[str, Any], stem: str, options: list[dict[str, str]], qid: str
) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    labels = [item["label"] for item in options]
    answer = question["answer"].strip().upper()
    letters = "".join(ch for ch in answer if ch.isalpha())
    qtype = question["type"].strip()
    if len(letters) > 1 and qtype == "单选":
        flags.append(_flag("Q-AMB-KEY-MULTI", f"answer={answer}", qid, AMBIGUITY_RULES))
    if not letters or any(ch not in labels for ch in letters):
        flags.append(_flag("Q-AMB-KEY-MISSING", f"answer='{answer}'", qid, AMBIGUITY_RULES))

    texts = [normalize(item["text"]) for item in options]
    dup_labels = [labels[pos] for pos, text in enumerate(texts) if texts.count(text) > 1]
    if dup_labels:
        flags.append(
            _flag("Q-AMB-OPTION-DUP", f"options={','.join(sorted(set(dup_labels)))}", qid,
                  AMBIGUITY_RULES)
        )

    with_unit = [
        labels[pos] for pos, text in enumerate(texts) if any(token in text for token in UNIT_TOKENS)
    ]
    lengths = [len(text) for text in texts]
    short, long = min(lengths), max(lengths)
    if with_unit and len(with_unit) != len(texts):
        flags.append(
            _flag("Q-AMB-OPTION-SHAPE", f"unit_mixed={','.join(with_unit)}", qid,
                  AMBIGUITY_RULES)
        )
    elif short and long / short >= 3 and short < 8:
        flags.append(
            _flag("Q-AMB-OPTION-SHAPE", f"length_skew={short}/{long}", qid, AMBIGUITY_RULES)
        )

    matched = [word for word in NEGATION_WORDS if word in stem]
    if len(matched) >= 2:
        flags.append(
            _flag("Q-AMB-NEG-CONFLICT", f"words={'/'.join(matched)}", qid, AMBIGUITY_RULES)
        )
    return flags


def _candidates(
    subject: str, grade: int, stage: str, stem: str, options: list[dict[str, str]]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for node in KNOWLEDGE_MAP.get(subject, []):
        stem_hits = _scan(stem, node["terms"])
        option_hits: list[tuple[str, str]] = []
        for option in options:
            for hit in _scan(normalize(option["text"]), node["terms"]):
                option_hits.append((option["label"], hit[0]))
        score = 2 * len(stem_hits) + len(option_hits)
        if score <= 0:
            continue
        terms: list[str] = []
        for term, _, _ in stem_hits:
            if term not in terms:
                terms.append(term)
        for _, term in option_hits:
            if term not in terms:
                terms.append(term)
        items.append(
            {
                "code": node["code"],
                "name": node["name"],
                "score": score,
                "stem_hits": [term for term, _, _ in stem_hits],
                "hit_terms": terms,
                "option_hits": [label for label, _ in option_hits],
                "stage": node["stage"],
                "grade_min": node["grade_min"],
                "grade_max": node["grade_max"],
                "in_stage": node["stage"] == stage,
                "in_grade": node["grade_min"] <= grade,
            }
        )
    items.sort(key=lambda item: (-item["score"], item["code"]))
    return items


def _scope(
    candidates: list[dict[str, Any]],
    grade: int,
    stage: str,
    stem: str,
    options: list[dict[str, str]],
    qid: str,
) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    for item in candidates:
        if not item["in_stage"]:
            flags.append(
                _flag(
                    "Q-SCOPE-STAGE",
                    f"node={item['code']}({item['stage']})",
                    qid,
                    SCOPE_RULES,
                )
            )
        elif not item["in_grade"]:
            flags.append(
                _flag(
                    "Q-SCOPE-GRADE",
                    f"node={item['code']}(>={item['grade_min']}年级)",
                    qid,
                    SCOPE_RULES,
                )
            )
    haystack = [stem] + [normalize(option["text"]) for option in options]
    for term in EXTENSION_TERMS:
        if any(term in text for text in haystack):
            flags.append(_flag("Q-SCOPE-EXT", f"term={term}", qid, SCOPE_RULES))
    return flags


def _question(question: dict[str, Any], subject: str, grade: int, stage: str) -> dict[str, Any]:
    qid = question["qid"].strip()
    stem = normalize(question["stem"])
    options = [
        {"label": str(item["label"]).strip(), "text": str(item["text"])}
        for item in question["options"]
    ]
    candidates = _candidates(subject, grade, stage, stem, options)
    top = candidates[0]["score"] if candidates else 0
    min_primary = round(0.7 * top, 2) if top else 0.0
    high_link = round(0.4 * top, 2) if top else 0.0
    eligible = [item["code"] for item in candidates if item["score"] >= min_primary]
    flags = _ambiguity(question, stem, options, qid) + _scope(
        candidates, grade, stage, stem, options, qid
    )
    flags.sort(key=lambda item: item["code"])
    issue_codes = sorted({item["code"] for item in flags})
    severities = {item["severity"] for item in flags}
    max_severity = "阻断" if "阻断" in severities else ("提醒" if severities else None)
    verdict = {"阻断": "需修改", "提醒": "建议复核"}.get(max_severity or "", "")
    numerals = _digits(stem)
    for option in options:
        numerals.extend(_digits(normalize(option["text"])))
    numerals.extend(_digits(qid))
    numerals.extend(_digits(question["answer"]))
    numerals.append(str(grade))
    numerals.append(str(len(options)))
    score = round(
        0.35 * len(options)
        + 0.015 * len(stem)
        + 0.9 * len(candidates)
        + (0.6 if numerals else 0.0)
        + 0.8 * len(flags),
        2,
    )
    ordered: list[str] = []
    for value in numerals:
        if value not in ordered:
            ordered.append(value)
        trimmed = value.lstrip("0") or "0"
        if trimmed not in ordered:
            ordered.append(trimmed)
    return {
        "qid": qid,
        "type": question["type"].strip(),
        "stem": question["stem"].strip(),
        "answer": question["answer"].strip(),
        "option_labels": [option["label"] for option in options],
        "option_count": len(options),
        "stem_len": len(stem),
        "numerals": ordered,
        "candidates": candidates,
        "max_score": top,
        "min_primary_score": min_primary,
        "high_link_score": high_link,
        "eligible": eligible,
        "required_primary": eligible[0] if len(eligible) == 1 else "",
        "high_link": [item["code"] for item in candidates if item["score"] >= high_link]
        if top
        else [],
        "flags": flags,
        "issue_codes": issue_codes,
        "max_severity": max_severity,
        "required_verdict": verdict,
        "difficulty": _band(score),
        "difficulty_score": score,
        "evidence_anchors": sorted(item["anchor"] for item in flags),
        "extension_terms": [
            item["detail"].split("=", 1)[1] for item in flags if item["code"] == "Q-SCOPE-EXT"
        ],
    }


def build_facts(case: dict[str, Any]) -> dict[str, Any]:
    bank = case["facts"]["bank"]
    subject = bank["subject"].strip()
    grade = grade_number(bank["grade"])
    stage = stage_of(grade)
    questions = [_question(item, subject, grade, stage) for item in case["facts"]["questions"]]
    by_issue: dict[str, int] = {}
    by_difficulty: dict[str, int] = {"基础": 0, "中等": 0, "较难": 0}
    for question in questions:
        by_difficulty[question["difficulty"]] += 1
        for code in question["issue_codes"]:
            by_issue[code] = by_issue.get(code, 0) + 1
    flagged = [item for item in questions if item["issue_codes"]]
    blocking = [item for item in flagged if item["max_severity"] == "阻断"]
    mapped = [item for item in questions if item["candidates"]]
    counts = {
        "questions": len(questions),
        "candidates": sum(len(item["candidates"]) for item in questions),
        "mapped_questions": len(mapped),
        "unmapped_questions": len(questions) - len(mapped),
        "ambiguity_flags": sum(
            1 for item in questions for flag in item["flags"]
            if flag["code"] in AMBIGUITY_RULES
        ),
        "scope_flags": sum(
            1 for item in questions for flag in item["flags"] if flag["code"] in SCOPE_RULES
        ),
        "flagged_questions": len(flagged),
        "blocking_questions": len(blocking),
        "reminder_questions": len(flagged) - len(blocking),
        "tag_coverage_rate": round(len(mapped) / len(questions), 4),
        "by_issue": dict(sorted(by_issue.items())),
        "by_difficulty": by_difficulty,
    }
    return {
        "subject": subject,
        "grade": bank["grade"].strip(),
        "grade_number": grade,
        "stage": stage,
        "paper_type": str(bank.get("paper_type", "")).strip(),
        "counts": counts,
        "questions": questions,
    }


__all__ = ["build_facts"]
