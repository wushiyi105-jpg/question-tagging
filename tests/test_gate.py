"""Gate layer: 18 checks across seven families, one mutation per family."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from question_tagging.domain.facts import build_facts
from question_tagging.domain.gate import GateRejected, check_output, require_pass
from tests.fixture_model import build_output

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "question-tagging-case.json"


def setup() -> tuple[dict[str, Any], dict[str, Any]]:
    case = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    facts = build_facts(case)
    return facts, build_output(facts)


def broken(mutate) -> dict[str, Any]:
    facts, output = setup()
    payload = copy.deepcopy(output)
    mutate(payload, facts)
    return check_output(payload, facts)


def failed(report: dict[str, Any]) -> set[str]:
    return set(report["failed"])


def tag(output: dict[str, Any], qid: str) -> dict[str, Any]:
    return next(item for item in output["tags"] if item["qid"] == qid)


def annotation(output: dict[str, Any], qid: str) -> dict[str, Any]:
    return next(item for item in output["annotations"] if item["qid"] == qid)


def test_valid_output_passes_every_check() -> None:
    facts, output = setup()
    report = check_output(output, facts)
    assert report["passed"] is True
    assert report["counts"] == {"checks": 18, "failed": 0}
    families = {item["family"] for item in report["checks"]}
    assert families == {"结构", "覆盖", "一致", "证据", "可执行", "引用", "禁用"}


def test_short_rationale_fails_g1() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        tag(payload, "Q01")["rationale"] = "太短"

    assert "G1-3" in failed(broken(mutate))


def test_missing_annotation_fails_coverage() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        payload["annotations"] = [item for item in payload["annotations"] if item["qid"] != "Q08"]

    assert "G2-2" in failed(broken(mutate))


def test_missing_checklist_fails_coverage() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        payload["checklist"] = payload["checklist"][1:]

    assert "G2-3" in failed(broken(mutate))


def test_primary_outside_pool_fails_consistency() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        tag(payload, "Q05")["primary_tag"] = "BIO7-U2-K2"

    assert "G3-1" in failed(broken(mutate))


def test_wrong_verdict_fails_consistency() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        annotation(payload, "Q13")["verdict"] = "建议复核"

    assert "G3-2" in failed(broken(mutate))


def test_difficulty_rewrite_fails_consistency() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        tag(payload, "Q03")["difficulty"] = "基础"

    assert "G3-3" in failed(broken(mutate))


def test_rationale_without_hit_term_fails_evidence() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        tag(payload, "Q02")["rationale"] = "Q02 这道题的标签由教研按经验统一指定，与词表无关。"

    assert "G4-1" in failed(broken(mutate))


def test_anchor_edit_fails_evidence() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        annotation(payload, "Q12")["evidence_refs"] = ["Q12:Q-SCOPE-STAGE"]

    assert "G4-2" in failed(broken(mutate))


def test_borrowed_number_fails_evidence() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        tag(payload, "Q04")["rationale"] = (
            "Q04 题干出现呼吸作用，主体考查呼吸作用，按 99 份样卷的标注口径归档。"
        )

    assert "G4-3" in failed(broken(mutate))


def test_suggestion_without_action_fails_actionability() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        annotation(payload, "Q09")["suggestion"] = "这道题的选项形式不太整齐，待后续再看。"

    assert "G5-1" in failed(broken(mutate))


def test_unknown_code_fails_reference() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        tag(payload, "Q01")["secondary_tags"] = ["BIOX-9-K9"]

    report = broken(mutate)
    assert "G6-1" in failed(report)


def test_mask_phrase_fails_ban() -> None:
    def mutate(payload: dict[str, Any], facts: dict[str, Any]) -> None:
        annotation(payload, "Q07")["suggestion"] = "直接改答案键删掉多余标号，不必复核。"

    assert "G7-1" in failed(broken(mutate))


def test_require_pass_raises_with_report() -> None:
    facts, output = setup()
    output["summary"] = "太短"
    report = check_output(output, facts)
    with pytest.raises(GateRejected) as exc:
        require_pass(report)
    assert exc.value.report["passed"] is False

