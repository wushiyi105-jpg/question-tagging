"""Facts layer: candidate pool, ambiguity, scope and difficulty are program-owned."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from question_tagging.domain.engine import build_draft
from question_tagging.domain.facts import _scan, build_facts
from question_tagging.domain.spec import CaseValidationError, grade_number, stage_of

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "question-tagging-case.json"


def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def facts() -> dict[str, Any]:
    return build_facts(sample())


def by_qid(data: dict[str, Any], qid: str) -> dict[str, Any]:
    return next(item for item in data["questions"] if item["qid"] == qid)


def test_counts_are_stable() -> None:
    counts = facts()["counts"]
    assert counts["questions"] == 14
    assert counts["candidates"] == 19
    assert counts["mapped_questions"] == 13
    assert counts["unmapped_questions"] == 1
    assert counts["ambiguity_flags"] == 7
    assert counts["scope_flags"] == 3
    assert counts["flagged_questions"] == 9
    assert counts["blocking_questions"] == 5
    assert counts["reminder_questions"] == 4
    assert counts["tag_coverage_rate"] == 0.9286
    assert counts["by_difficulty"] == {"基础": 4, "中等": 7, "较难": 3}


def test_longest_term_wins() -> None:
    assert _scan("能量释放", ["能量", "能量释放"]) == [("能量释放", 0, 4)]


def test_tie_leaves_the_choice_to_the_model() -> None:
    data = facts()
    tie = by_qid(data, "Q05")
    assert tie["eligible"] == ["BIO7-U3-K1", "BIO7-U3-K2"]
    assert tie["required_primary"] == ""
    forced = by_qid(data, "Q04")
    assert forced["eligible"] == ["BIO7-U3-K2"]
    assert forced["required_primary"] == "BIO7-U3-K2"


def test_ambiguity_rules_are_detected() -> None:
    data = facts()
    assert by_qid(data, "Q06")["issue_codes"] == ["Q-AMB-OPTION-DUP"]
    assert by_qid(data, "Q07")["issue_codes"] == ["Q-AMB-KEY-MULTI"]
    assert by_qid(data, "Q08")["issue_codes"] == ["Q-AMB-KEY-MISSING"]
    assert by_qid(data, "Q09")["issue_codes"] == ["Q-AMB-OPTION-SHAPE"]
    assert "Q-AMB-NEG-CONFLICT" in by_qid(data, "Q11")["issue_codes"]
    assert by_qid(data, "Q01")["issue_codes"] == []


def test_scope_rules_and_anchors() -> None:
    data = facts()
    grade = by_qid(data, "Q12")
    assert grade["issue_codes"] == ["Q-SCOPE-GRADE"]
    assert grade["max_severity"] == "阻断"
    assert grade["required_verdict"] == "需修改"
    assert grade["evidence_anchors"] == ["Q12:Q-SCOPE-GRADE"]
    stage = by_qid(data, "Q13")
    assert stage["issue_codes"] == ["Q-SCOPE-STAGE"]
    assert stage["required_verdict"] == "需修改"
    ext = by_qid(data, "Q14")
    assert ext["candidates"] == []
    assert ext["issue_codes"] == ["Q-SCOPE-EXT"]
    assert ext["max_severity"] == "提醒"
    assert ext["required_verdict"] == "建议复核"


def test_difficulty_band_follows_the_formula() -> None:
    data = facts()
    for question in data["questions"]:
        score = question["difficulty_score"]
        if score < 3.3:
            assert question["difficulty"] == "基础"
        elif score < 4.2:
            assert question["difficulty"] == "中等"
        else:
            assert question["difficulty"] == "较难"


def test_grade_and_stage_mapping() -> None:
    assert grade_number("七年级") == 7
    assert grade_number("八年级") == 8
    assert stage_of(9) == "初中"
    assert stage_of(10) == "高中"


def test_unknown_subject_is_rejected() -> None:
    case = sample()
    case["facts"]["bank"]["subject"] = "地理"
    try:
        build_draft(case)
    except CaseValidationError as exc:
        assert "subject" in str(exc)
    else:
        raise AssertionError("unknown subject must be rejected")
