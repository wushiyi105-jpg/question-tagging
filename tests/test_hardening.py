"""QT-R1/QT-R2 hardening: rebuild-on-confirm, plan verification, live settings."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import pytest

from question_tagging.domain import ai_settings
from question_tagging.domain.engine import (
    apply_edits,
    confirm_review,
    run_agent_review,
    run_review,
)
from question_tagging.domain.facts import build_facts
from question_tagging.domain.model import ModelConfig
from tests.fixture_model import build_output


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch, model_server: Any, tmp_path: Path) -> Any:
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("QUESTION_TAGGING_DB", str(tmp_path / "reviews.sqlite3"))
    return model_server


def _plan_steps(case: dict[str, Any]) -> list[dict[str, Any]]:
    facts = build_facts(case)
    return [
        {
            "action": "tool",
            "tool": "tagging_overview",
            "args": {},
            "reason": "先确认本批题量、候选规模与阻断题数量",
        },
        {
            "action": "final",
            "output": build_output(facts),
            "reason": "总览已给出候选与标记分布，可以逐题选标签并写批注",
        },
    ]


def _base_review(case: dict[str, Any], configured: Any) -> dict[str, Any]:
    configured.answer(build_output(build_facts(case)))
    return run_review(case, config=ModelConfig(configured.base_url, "synthetic-model", "", 5))


def test_b_stage_rejects_plan(sample_case: dict[str, Any], configured: Any) -> None:
    review = _base_review(sample_case, configured)
    review["agent_plan"] = {"trace": [], "step_count": 0}
    with pytest.raises(ValueError, match="B 阶段"):
        confirm_review(review)


def test_c_stage_requires_plan(sample_case: dict[str, Any], configured: Any) -> None:
    configured.enqueue(_plan_steps(sample_case))
    review = run_agent_review(
        sample_case, config=ModelConfig(configured.base_url, "synthetic-model", "", 5)
    )
    review["agent_plan"] = None
    with pytest.raises(ValueError, match="C 阶段"):
        confirm_review(review)


def test_confirm_rebuilds_case_facts(sample_case: dict[str, Any], configured: Any) -> None:
    review = _base_review(sample_case, configured)
    review["case"]["facts"]["questions"][0]["stem"] = "被篡改的题干"
    with pytest.raises(ValueError, match="输入|硬事实|case"):
        confirm_review(review)


def test_confirm_rejects_plan_summary_tamper(
    sample_case: dict[str, Any], configured: Any
) -> None:
    configured.enqueue(_plan_steps(sample_case))
    review = run_agent_review(
        sample_case, config=ModelConfig(configured.base_url, "synthetic-model", "", 5)
    )
    review["agent_plan"]["step_count"] = 99
    with pytest.raises(ValueError, match="规划"):
        confirm_review(review)


def test_confirm_rejects_final_output_mismatch(
    sample_case: dict[str, Any], configured: Any
) -> None:
    configured.enqueue(_plan_steps(sample_case))
    review = run_agent_review(
        sample_case, config=ModelConfig(configured.base_url, "synthetic-model", "", 5)
    )
    review["agent_plan"]["trace"][-1]["output"]["summary"] += "（篡改）"
    with pytest.raises(ValueError):
        confirm_review(review)


def test_confirm_rejects_model_meta_tamper(
    sample_case: dict[str, Any], configured: Any
) -> None:
    review = _base_review(sample_case, configured)
    review["model_meta"]["http_requests"] = 99
    with pytest.raises(ValueError, match="模型调用"):
        confirm_review(review)


def test_noop_edit_keeps_review_id(sample_case: dict[str, Any], configured: Any) -> None:
    review = _base_review(sample_case, configured)
    same = apply_edits(review, tags=copy.deepcopy(review["model_output"]["tags"]))
    assert same["review_id"] == review["review_id"]
    assert same["edited"] is False


def test_edited_review_preserves_original_and_replays(
    sample_case: dict[str, Any], configured: Any
) -> None:
    review = _base_review(sample_case, configured)
    tags = copy.deepcopy(review["model_output"]["tags"])
    target = next(item for item in tags if item["qid"] == "Q05")
    target["primary_tag"] = "BIO7-U3-K1"
    target["secondary_tags"] = ["BIO7-U3-K2"]
    target["rationale"] = "Q05 题干并列出现光合作用与呼吸作用，按设问重心改挂光合作用作为主标签。"
    edited = apply_edits(review, tags=tags)
    assert edited["edited"] is True
    assert edited["original_output"] == review["original_output"]
    assert edited["model_output"] != edited["original_output"]
    assert edited["edit_log"][0]["field"] == "tags"
    assert len(edited["edited_output_sha256"]) == 64
    assert confirm_review(edited)["status"] == "confirmed"

    broken = copy.deepcopy(edited)
    broken["edit_log"][0]["before"][0]["primary_tag"] = "BIO7-U2-K2"
    with pytest.raises(ValueError, match="编辑日志"):
        confirm_review(broken)


def test_settings_field_priority_and_clear(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("QUESTION_TAGGING_DB", str(tmp_path / "settings.sqlite3"))
    monkeypatch.setenv("LLM_BASE_URL", "http://env.example/v1")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    view = ai_settings.save_settings("http://db.example/v1", "db-model", "db-key")
    assert view["sources"]["LLM_BASE_URL"] == "environment"
    assert view["sources"]["LLM_MODEL"] == "database"
    assert view["sources"]["LLM_API_KEY"] == "database"
    cfg = ai_settings.effective_config()
    assert cfg.base_url == "http://env.example/v1"
    assert cfg.model == "db-model"
    assert cfg.api_key == "db-key"

    monkeypatch.setenv("LLM_API_KEY", "env-key")
    cleared = ai_settings.clear_key()
    assert cleared["saved"]["has_key"] is False
    assert cleared["key_masked"] == "••••-key"
    assert ai_settings.effective_config().api_key == "env-key"


def test_apply_env_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    before = dict(os.environ)
    ai_settings.apply_env()
    assert dict(os.environ) == before