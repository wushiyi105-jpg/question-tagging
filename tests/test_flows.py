"""Flow layer: model-backed run, edits, confirm, store, web and CLI."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from question_tagging.domain import store
from question_tagging.domain.engine import (
    apply_edits,
    confirm_review,
    now_text,
    run_review,
)
from question_tagging.domain.facts import build_facts
from question_tagging.domain.gate import GateRejected
from question_tagging.domain.model import ModelConfig, ModelNotConfigured
from question_tagging.iface.cli import app as cli_app
from question_tagging.iface.web import app as web_app
from tests.conftest import SAMPLE_PATH, ModelState
from tests.fixture_model import build_output

runner = CliRunner()
client = TestClient(web_app)


def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def config(server: ModelState) -> ModelConfig:
    return ModelConfig(base_url=server.base_url, model="fixture-tagger", api_key="", timeout=5)


def run(model_server: ModelState) -> dict[str, Any]:
    model_server.answer(build_output(build_facts(sample())))
    return run_review(sample(), config=config(model_server))


def test_run_review_end_to_end(model_server: ModelState) -> None:
    review = run(model_server)
    assert review["status"] == "validated"
    assert review["review_id"].startswith("QT-")
    assert review["edited"] is False
    assert review["gate"]["passed"] is True
    assert review["gate"]["counts"]["checks"] == 18
    assert review["model_meta"]["http_requests"] == 1
    assert "题目标签与歧义批注" in review["sheet_markdown"]
    assert review["hard_facts"]["counts"]["questions"] == 14
    q05 = next(item for item in review["model_output"]["tags"] if item["qid"] == "Q05")
    assert q05["primary_tag"] == "BIO7-U3-K2"
    assert len(review["final_sha256"]) == 64


def test_unconfigured_model_blocks_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    with pytest.raises(ModelNotConfigured):
        run_review(sample())


def test_store_upserts_by_case_and_input(tmp_path: Path, model_server: ModelState) -> None:
    review = run(model_server)
    conn = store.connect(tmp_path / "sheets.sqlite3")
    try:
        store.save_review(conn, review)
        store.save_review(conn, review)
        assert store.count_reviews(conn) == 1
        assert store.get_review(conn, review["review_id"]) is not None
        assert store.get_by_input(conn, review["input_sha256"]) is not None
        items = store.list_reviews(conn)
        assert items[0]["questions"] == 14
        assert items[0]["coverage"] == 0.9286
    finally:
        conn.close()


def test_edits_repick_inside_the_pool(model_server: ModelState) -> None:
    review = run(model_server)
    tags = [dict(item) for item in review["model_output"]["tags"]]
    target = next(item for item in tags if item["qid"] == "Q05")
    target["primary_tag"] = "BIO7-U3-K1"
    target["secondary_tags"] = ["BIO7-U3-K2"]
    target["rationale"] = "Q05 题干并列出现光合作用与呼吸作用，按设问重心改挂光合作用作为主标签。"
    edited = apply_edits(review, tags=tags)
    assert edited["edited"] is True
    assert edited["review_id"] != review["review_id"]
    assert edited["review_id"].startswith("QT-")
    q05 = next(item for item in edited["model_output"]["tags"] if item["qid"] == "Q05")
    assert q05["primary_tag"] == "BIO7-U3-K1"


def test_edits_outside_pool_are_rejected(model_server: ModelState) -> None:
    review = run(model_server)
    tags = [dict(item) for item in review["model_output"]["tags"]]
    target = next(item for item in tags if item["qid"] == "Q05")
    target["primary_tag"] = "BIO7-U2-K2"
    with pytest.raises(GateRejected):
        apply_edits(review, tags=tags)


def test_confirm_is_idempotent_and_locks_edits(model_server: ModelState) -> None:
    review = run(model_server)
    confirmed = confirm_review(review)
    assert confirmed["status"] == "confirmed"
    assert confirm_review(confirmed)["status"] == "confirmed"
    with pytest.raises(ValueError):
        apply_edits(confirmed, tags=[])


def test_tampered_digest_is_refused(model_server: ModelState) -> None:
    review = run(model_server)
    review["model_output"]["summary"] = review["model_output"]["summary"] + "（被改过）"
    with pytest.raises(ValueError):
        confirm_review(review)


def test_web_surface(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                     model_server: ModelState) -> None:
    monkeypatch.setenv("QUESTION_TAGGING_DB", str(tmp_path / "web.sqlite3"))
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "fixture-tagger")
    model_server.answer(build_output(build_facts(sample())))

    assert client.get("/healthz").json()["status"] == "ok"
    assert client.get("/sample").json()["case_id"] == "question-tagging-synthetic-001"
    page = client.get("/")
    assert page.status_code == 200
    assert "题库标注" in page.text

    broken = sample()
    broken["sources"] = []
    assert client.post("/intake", json=broken).status_code == 422
    assert client.post("/intake", json=sample()).json()["status"] == "model_pending"

    created = client.post("/reviews", json=sample())
    assert created.status_code == 200, created.text
    review = created.json()
    review_id = review["review_id"]
    assert client.get("/reviews").json()[0]["review_id"] == review_id
    assert client.get(f"/reviews/{review_id}").json()["status"] == "validated"
    assert "题目标签与歧义批注" in client.get(f"/reviews/{review_id}/card").text

    tags = review["model_output"]["tags"]
    target = next(item for item in tags if item["qid"] == "Q05")
    target["primary_tag"] = "BIO7-U3-K1"
    target["secondary_tags"] = ["BIO7-U3-K2"]
    target["rationale"] = "Q05 题干并列出现光合作用与呼吸作用，按设问重心改挂光合作用作为主标签。"
    edited = client.post(f"/reviews/{review_id}/edits", json={"tags": tags})
    assert edited.status_code == 200, edited.text
    edited_id = edited.json()["review_id"]
    assert edited.json()["edited"] is True
    confirmed = client.post(f"/reviews/{edited_id}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    locked = client.post(f"/reviews/{edited_id}/edits", json={"tags": tags})
    assert locked.status_code == 422


def test_web_model_failure_returns_502(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                       model_server: ModelState) -> None:
    monkeypatch.setenv("QUESTION_TAGGING_DB", str(tmp_path / "web.sqlite3"))
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "fixture-tagger")
    model_server.fail(500)
    response = client.post("/reviews", json=sample())
    assert response.status_code == 502


def test_cli_round_trip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                        model_server: ModelState) -> None:
    db = tmp_path / "cli.sqlite3"
    draft_path = tmp_path / "draft.json"
    result = runner.invoke(
        cli_app, ["intake", "--input", str(SAMPLE_PATH), "--out", str(draft_path)]
    )
    assert result.exit_code == 0, result.output
    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    assert draft["status"] == "model_pending"
    assert draft["hard_fact_summary"]["questions"] == 14

    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "fixture-tagger")
    model_server.answer(build_output(build_facts(sample())))
    review_path = tmp_path / "review.json"
    result = runner.invoke(
        cli_app, ["run", "--input", str(SAMPLE_PATH), "--db", str(db), "--out", str(review_path)]
    )
    assert result.exit_code == 0, result.output
    review = json.loads(review_path.read_text(encoding="utf-8"))
    assert review["review_id"].startswith("QT-")

    review_id = review["review_id"]
    result = runner.invoke(cli_app, ["show", "--review", review_id, "--db", str(db)])
    assert result.exit_code == 0 and "题目标签与歧义批注" in result.output
    export_path = tmp_path / "sheet.md"
    result = runner.invoke(
        cli_app, ["export", "--review", review_id, "--out", str(export_path), "--db", str(db)]
    )
    assert result.exit_code == 0 and export_path.exists()
    result = runner.invoke(cli_app, ["history", "--db", str(db)])
    assert result.exit_code == 0 and review_id in result.output
    result = runner.invoke(cli_app, ["confirm", "--review", review_id, "--db", str(db)])
    assert result.exit_code == 0
    result = runner.invoke(cli_app, ["doctor"])
    assert result.exit_code == 0 and "package=question_tagging" in result.output


def test_cli_revise_applies_tags(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                 model_server: ModelState) -> None:
    db = tmp_path / "cli.sqlite3"
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "fixture-tagger")
    model_server.answer(build_output(build_facts(sample())))
    result = runner.invoke(cli_app, ["run", "--input", str(SAMPLE_PATH), "--db", str(db)])
    assert result.exit_code == 0, result.output
    conn = store.connect(db)
    try:
        review = store.list_reviews(conn)[0]
        review_id = review["review_id"]
        payload = store.get_review(conn, review_id)
    finally:
        conn.close()
    tags = payload["model_output"]["tags"]
    target = next(item for item in tags if item["qid"] == "Q05")
    target["primary_tag"] = "BIO7-U3-K1"
    target["secondary_tags"] = ["BIO7-U3-K2"]
    target["rationale"] = "Q05 题干并列出现光合作用与呼吸作用，按设问重心改挂光合作用作为主标签。"
    tags_path = tmp_path / "tags.json"
    tags_path.write_text(json.dumps({"tags": tags}, ensure_ascii=False), encoding="utf-8")
    result = runner.invoke(
        cli_app, ["revise", "--review", review_id, "--tags", str(tags_path), "--db", str(db)]
    )
    assert result.exit_code == 0, result.output
    conn = store.connect(db)
    try:
        latest = store.list_reviews(conn)[0]
        assert latest["edited"] is True
        assert store.count_reviews(conn) == 1
        after = store.get_review(conn, latest["review_id"])
        q05 = next(item for item in after["model_output"]["tags"] if item["qid"] == "Q05")
        assert q05["primary_tag"] == "BIO7-U3-K1"
    finally:
        conn.close()


def test_now_text_is_cst() -> None:
    text = now_text()
    assert "T" in text and len(text) >= 19


def test_synthetic_evidence_written(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                    model_server: ModelState) -> None:
    target = os.environ.get("QUESTION_TAGGING_SYNTHETIC_EVIDENCE")
    if not target:
        pytest.skip("evidence path not configured")
    monkeypatch.setenv("QUESTION_TAGGING_DB", str(tmp_path / "evidence.sqlite3"))
    review = run(model_server)
    counts = review["hard_facts"]["counts"]
    primary = {item["qid"]: item["primary_tag"] for item in review["model_output"]["tags"]}
    evidence = {
        "synthetic": True,
        "model": review["model_meta"]["model"],
        "model_run_status": review["status"],
        "http_requests": review["model_meta"]["http_requests"],
        "gate_passed": review["gate"]["passed"],
        "gate_checks": review["gate"]["counts"]["checks"],
        "questions": counts["questions"],
        "counts": {
            "questions": counts["questions"],
            "candidates": counts["candidates"],
            "mapped_questions": counts["mapped_questions"],
            "unmapped_questions": counts["unmapped_questions"],
            "ambiguity_flags": counts["ambiguity_flags"],
            "scope_flags": counts["scope_flags"],
            "flagged_questions": counts["flagged_questions"],
            "blocking_questions": counts["blocking_questions"],
            "reminder_questions": counts["reminder_questions"],
            "tag_coverage_rate": counts["tag_coverage_rate"],
            "by_issue": counts["by_issue"],
            "by_difficulty": counts["by_difficulty"],
        },
        "primary_tags": primary,
        "review_id": review["review_id"],
        "input_sha256": review["input_sha256"],
        "hard_facts_sha256": review["hard_facts_sha256"],
        "final_sha256": review["final_sha256"],
        "sheet_bytes": len(review["sheet_markdown"].encode("utf-8")),
    }
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    assert path.exists()



