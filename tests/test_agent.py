"""Tool-or-final agent behaviour, confirmation replay, BYOK and seven pages."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from question_tagging.domain.engine import confirm_review, run_agent_review
from question_tagging.domain.facts import build_facts
from question_tagging.domain.plan import PlanError
from question_tagging.iface.web import app as web_app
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


def test_agent_reads_tool_before_final(
    sample_case: dict[str, Any], configured: Any
) -> None:
    configured.enqueue(_plan_steps(sample_case))
    review = run_agent_review(sample_case)
    assert review["agent_plan"]["step_count"] == 2
    assert review["agent_plan"]["tool_calls"] == 1
    assert review["agent_plan"]["tools"] == ["tagging_overview"]
    assert review["model_meta"]["http_requests"] == 2
    assert review["gate"]["passed"] is True
    assert review["review_id"].startswith("QT-")


def test_final_before_tool_is_rejected(
    sample_case: dict[str, Any], configured: Any
) -> None:
    configured.enqueue(
        [
            {
                "action": "final",
                "output": build_output(build_facts(sample_case)),
                "reason": "直接收口",
            }
        ]
    )
    with pytest.raises(PlanError):
        run_agent_review(sample_case)


def test_confirm_replays_observations(
    sample_case: dict[str, Any], configured: Any
) -> None:
    configured.enqueue(_plan_steps(sample_case))
    review = run_agent_review(sample_case)
    assert confirm_review(review)["status"] == "confirmed"
    tampered = copy.deepcopy(review)
    tampered["agent_plan"]["trace"][0]["observation"]["counts"]["candidates"] = 999
    with pytest.raises(PlanError):
        confirm_review(tampered)


def test_agent_http_flow_and_evidence(
    sample_case: dict[str, Any], configured: Any
) -> None:
    configured.enqueue(_plan_steps(sample_case))
    client = TestClient(web_app)
    response = client.post("/agent/reviews", json=sample_case)
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["agent_plan"]["tool_calls"] == 1
    detail = client.get(f"/reviews/{review['review_id']}")
    assert detail.status_code == 200
    target_path = os.environ.get("QUESTION_TAGGING_AGENT_EVIDENCE")
    if target_path:
        target = Path(target_path)
        evidence = {
            "artifact_kind": review["artifact_kind"],
            "final_sha256": review["final_sha256"],
            "gate_checks": len(review["gate"]["checks"]),
            "gate_passed": review["gate"]["passed"],
            "model_http_requests": review["model_meta"]["http_requests"],
            "plan": {
                "step_count": review["agent_plan"]["step_count"],
                "tool_calls": review["agent_plan"]["tool_calls"],
                "tools": review["agent_plan"]["tools"],
            },
            "review_id": review["review_id"],
            "synthetic": True,
        }
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def test_agent_without_model_returns_502(
    sample_case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    client = TestClient(web_app)
    response = client.post("/agent/reviews", json=sample_case)
    assert response.status_code == 502


def test_seven_pages_and_byok_masking(configured: Any) -> None:
    client = TestClient(web_app)
    for path in ("/", "/workbench", "/method", "/assistant", "/settings", "/about"):
        assert client.get(path).status_code == 200, path
    assert client.get("/detail/QT-DOESNOTEXIST").status_code == 200
    saved = client.post(
        "/api/settings",
        json={"base_url": "http://127.0.0.1:9/v1", "model": "synthetic-plan", "api_key": "sk-9999"},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["saved"]["key_masked"] == "••••9999"
    assert body["saved"]["has_key"] is True
    assert body["sources"]["LLM_API_KEY"] == "environment"
    assert body["key_masked"] == "••••-key"
    assert "sk-9999" not in json.dumps(body, ensure_ascii=False)
    assert client.get("/api/settings").json()["has_key"] is True
