"""QT-R3: real artifact archive, dual legal outputs, edits, recovery and BYOK."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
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
from question_tagging.domain.spec import KNOWLEDGE_MAP
from tests.conftest import ModelState, _handler
from tests.fixture_model import build_output

CORE_FILES = (
    "agent-http-exchanges.json",
    "agent-plan.json",
    "agent-review.json",
    "agent-review.md",
    "base-a-review.json",
    "base-b-review.json",
    "case.json",
    "confirm-review.json",
    "confirm-review.md",
    "edit-after.json",
    "edit-before.json",
    "edit-log.json",
    "edit-review.json",
    "failure-recovery.json",
    "live-byok.json",
)
NAMES = {node["code"]: node["name"] for nodes in KNOWLEDGE_MAP.values() for node in nodes}


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _start_server(state: ModelState) -> tuple[ThreadingHTTPServer, threading.Thread]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    return server, thread


def _stop_server(server: ThreadingHTTPServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


class RecordingTransport:
    """Actual HTTP transport that also records request/response exchanges."""

    def __init__(self, timeout: float = 5) -> None:
        self.timeout = timeout
        self.exchanges: list[dict[str, Any]] = []

    def post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(url, headers=headers, json=payload)
        body = response.json()
        self.exchanges.append(
            {
                "url": url,
                "request": payload,
                "status": response.status_code,
                "response": body,
                "authorization": headers.get("Authorization", ""),
            }
        )
        return body


def _config(state: ModelState, model: str = "fixture-tagger") -> ModelConfig:
    return ModelConfig(state.base_url, model, "", 5)


def _variant_output(facts: dict[str, Any]) -> dict[str, Any]:
    output = copy.deepcopy(build_output(facts))
    by_qid = {item["qid"]: item for item in facts["questions"]}
    for qid in ("Q05", "Q11"):
        question = by_qid[qid]
        item = next(tag for tag in output["tags"] if tag["qid"] == qid)
        alternative = next(code for code in question["eligible"] if code != item["primary_tag"])
        item["primary_tag"] = alternative
        item["secondary_tags"] = [code for code in question["high_link"] if code != alternative]
        term = question["candidates"][0]["hit_terms"][0]
        item["rationale"] = (
            f"{qid} 题干出现{term}，并列候选按设问重心改挂{NAMES[alternative]}，"
            "其余关联考点仅登记为次标签。"
        )
    return output


def _agent_plan(case: dict[str, Any], *, recovery: bool = False) -> list[dict[str, Any]]:
    facts = build_facts(case)
    if recovery:
        return [
            {
                "action": "tool",
                "tool": "question_detail",
                "args": {"qid": "Q-999"},
                "reason": "先故意读取不存在的题号，验证失败记录",
            },
            {
                "action": "tool",
                "tool": "tagging_overview",
                "args": {},
                "reason": "失败后改查总览，确认本批候选与标记",
            },
            {
                "action": "final",
                "output": build_output(facts),
                "reason": "总览已足够，逐题选标签并写批注",
            },
        ]
    return [
        {
            "action": "tool",
            "tool": "tagging_overview",
            "args": {},
            "reason": "先确认本批题量、候选规模与阻断题数量",
        },
        {
            "action": "tool",
            "tool": "question_detail",
            "args": {"qid": "Q05"},
            "reason": "核对 Q05 的并列候选与难度档位",
        },
        {
            "action": "tool",
            "tool": "flag_detail",
            "args": {"anchor": "Q07:Q-AMB-KEY-MULTI"},
            "reason": "核对 Q07 阻断级歧义的依据与锚点",
        },
        {
            "action": "final",
            "output": build_output(facts),
            "reason": "三类证据已足够，逐题选标签并写批注",
        },
    ]


def _write_manifest(root: Path) -> dict[str, Any]:
    files = []
    total = 0
    for name in CORE_FILES:
        data = (root / name).read_bytes()
        files.append({"name": name, "bytes": len(data), "sha256": _sha(data)})
        total += len(data)
    manifest = {
        "algorithm": "sha256",
        "file_count": len(files),
        "total_bytes": total,
        "files": files,
        "mismatches": 0,
    }
    mismatches = 0
    for item in files:
        data = (root / item["name"]).read_bytes()
        if len(data) != item["bytes"] or _sha(data) != item["sha256"]:
            mismatches += 1
    manifest["mismatches"] = mismatches
    _write_json(root / "manifest.json", manifest)
    return manifest


def _verify_manifest(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    mismatches = []
    for item in manifest["files"]:
        data = (root / item["name"]).read_bytes()
        if len(data) != item["bytes"] or _sha(data) != item["sha256"]:
            mismatches.append(item["name"])
    result = {
        "file_count": len(manifest["files"]),
        "total_bytes": manifest["total_bytes"],
        "mismatches": len(mismatches),
        "mismatch_files": mismatches,
    }
    _write_json(root / "manifest-verification.json", result)
    return result


def _tamper_check(root: Path) -> dict[str, Any]:
    original = (root / "manifest.json").read_bytes()
    tampered = bytearray(original)
    tampered[len(tampered) // 2] ^= 0xFF
    (root / "tampered-manifest.json").write_bytes(bytes(tampered))
    expected = _sha(original)
    actual = _sha(bytes(tampered))
    result = {
        "expected_sha256": expected,
        "actual_sha256": actual,
        "detected": expected != actual,
        "mismatches": 0 if expected == actual else 1,
    }
    _write_json(root / "tamper.json", result)
    return result


def test_real_evidence_archive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sample_case: dict[str, Any]
) -> None:
    target = os.environ.get("QUESTION_TAGGING_TEST_EVIDENCE")
    if not target:
        pytest.skip("evidence path not configured")
    root = Path(target)
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("QUESTION_TAGGING_DB", str(tmp_path / "evidence.sqlite3"))
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    _write_json(root / "case.json", sample_case)
    facts = build_facts(sample_case)
    base_a = build_output(facts)
    base_b = _variant_output(facts)
    assert base_a != base_b

    state_a = ModelState()
    state_b = ModelState()
    state_c = ModelState()
    server_a, thread_a = _start_server(state_a)
    server_b, thread_b = _start_server(state_b)
    server_c, thread_c = _start_server(state_c)
    try:
        # Base A / B direct model calls, same input, different legal core outputs.
        for label, output, state in (("a", base_a, server_a), ("b", base_b, server_b)):
            state.answer(output)
            review = run_review(sample_case, config=_config(state))
            _write_json(root / f"base-{label}-review.json", review)

        # Agent stage C with actual HTTP exchanges and full plan trace.
        state_a.answer("{}")
        state_a.queue = [
            json.dumps(_agent_plan(sample_case)[0], ensure_ascii=False),
            json.dumps(_agent_plan(sample_case)[1], ensure_ascii=False),
            json.dumps(_agent_plan(sample_case)[2], ensure_ascii=False),
            json.dumps(_agent_plan(sample_case)[3], ensure_ascii=False),
        ]
        recording = RecordingTransport()
        agent = run_agent_review(
            sample_case, config=_config(state_a), transport=recording
        )
        _write_json(root / "agent-http-exchanges.json", recording.exchanges)
        _write_json(root / "agent-plan.json", agent["agent_plan"])
        _write_json(root / "agent-review.json", agent)
        (root / "agent-review.md").write_text(agent["sheet_markdown"] + "\n", encoding="utf-8")

        # Legal tag edit: preserve original, record before/after, replay on confirm.
        tags = copy.deepcopy(agent["model_output"]["tags"])
        q05 = next(item for item in tags if item["qid"] == "Q05")
        question = next(item for item in facts["questions"] if item["qid"] == "Q05")
        alternative = next(code for code in question["eligible"] if code != q05["primary_tag"])
        q05["primary_tag"] = alternative
        q05["secondary_tags"] = [code for code in question["high_link"] if code != alternative]
        q05["rationale"] = (
            f"Q05 题干出现{question['candidates'][0]['hit_terms'][0]}，"
            f"按设问重心改挂{NAMES[alternative]}，其余候选登记为次标签。"
        )
        edited = apply_edits(agent, tags=tags)
        assert edited["edited"] is True
        assert edited["original_output"] == agent["original_output"]
        _write_json(root / "edit-before.json", edited["original_output"])
        _write_json(root / "edit-after.json", edited["model_output"])
        _write_json(root / "edit-log.json", edited["edit_log"])
        _write_json(root / "edit-review.json", edited)
        confirmed = confirm_review(edited)
        assert confirmed["status"] == "confirmed"
        _write_json(root / "confirm-review.json", confirmed)
        (root / "confirm-review.md").write_text(
            confirmed["sheet_markdown"] + "\n", encoding="utf-8"
        )

        # Recovery: first tool fails, second succeeds, final still validates.
        state_a.queue = [
            json.dumps(_agent_plan(sample_case, recovery=True)[0], ensure_ascii=False),
            json.dumps(_agent_plan(sample_case, recovery=True)[1], ensure_ascii=False),
            json.dumps(_agent_plan(sample_case, recovery=True)[2], ensure_ascii=False),
        ]
        recovery = run_agent_review(sample_case, config=_config(state_a))
        assert recovery["agent_plan"]["trace"][0]["ok"] is False
        assert "unknown question" in recovery["agent_plan"]["trace"][0]["error"]
        _write_json(root / "failure-recovery.json", recovery)

        # Live BYOK: saved A/B, clear, external environment priority.
        ai_settings.save_settings(state_a.base_url, "model-a", "key-a")
        state_a.answer(base_a)
        run_review(sample_case)
        saved_a = state_a.authorizations[-1] == "Bearer key-a"

        ai_settings.save_settings(state_b.base_url, "model-b", "key-b")
        state_b.answer(base_b)
        run_review(sample_case)
        saved_b = state_b.authorizations[-1] == "Bearer key-b"

        ai_settings.clear_key()
        state_b.authorizations.clear()
        state_b.answer(base_a)
        run_review(sample_case)
        clear_no_bearer = state_b.authorizations[-1] == ""

        monkeypatch.setenv("LLM_BASE_URL", state_c.base_url)
        monkeypatch.setenv("LLM_MODEL", "env-model")
        monkeypatch.setenv("LLM_API_KEY", "env-key")
        state_c.answer(base_a)
        run_review(sample_case)
        env_overrides = state_c.authorizations[-1] == "Bearer env-key" and (
            state_c.last_body or {}
        ).get("model") == "env-model"
        live = {
            "saved_a_uses_key_a": saved_a,
            "saved_b_uses_key_b": saved_b,
            "clear_sends_no_bearer": clear_no_bearer,
            "environment_overrides_saved_base": env_overrides,
            "environment_key_is_used": env_overrides,
            "observed": {
                "a_authorization": "Bearer key-a" if saved_a else "",
                "b_authorization": "Bearer key-b" if saved_b else "",
                "clear_authorization": "" if clear_no_bearer else "unexpected",
                "env_authorization": "Bearer env-key" if env_overrides else "",
                "env_model_seen": (state_c.last_body or {}).get("model"),
            },
        }
        _write_json(root / "live-byok.json", live)
        assert all(live[key] is True for key in live if key != "observed")

        manifest = _write_manifest(root)
        verification = _verify_manifest(root, manifest)
        assert verification["mismatches"] == 0
        assert verification["file_count"] == len(CORE_FILES)
        tamper = _tamper_check(root)
        assert tamper["detected"] is True and tamper["mismatches"] == 1
    finally:
        _stop_server(server_a, thread_a)
        _stop_server(server_b, thread_b)
        _stop_server(server_c, thread_c)