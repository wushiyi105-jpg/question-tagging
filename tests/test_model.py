"""Model layer: configuration, transport failures and payload contents."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from question_tagging.domain.facts import build_facts
from question_tagging.domain.model import (
    ModelConfig,
    ModelHTTPError,
    ModelNotConfigured,
    ModelOutputError,
    ModelTimeout,
    build_payload,
    call_model,
    config_from_env,
    parse_output,
)
from tests.conftest import ModelState
from tests.fixture_model import build_output

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "question-tagging-case.json"


def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def config(server: ModelState, timeout: float = 5.0) -> ModelConfig:
    return ModelConfig(
        base_url=server.base_url, model="fixture-tagger", api_key="", timeout=timeout
    )


def test_missing_configuration_fails_loudly() -> None:
    with pytest.raises(ModelNotConfigured):
        config_from_env({})


def test_config_from_env_reads_values() -> None:
    cfg = config_from_env(
        {"LLM_BASE_URL": "https://example.test/v1/", "LLM_MODEL": "m1", "LLM_API_KEY": "k"}
    )
    assert cfg.base_url == "https://example.test/v1"
    assert cfg.model == "m1"
    assert cfg.api_key == "k"
    assert cfg.timeout == 30


def test_payload_carries_candidate_pool_and_anchors() -> None:
    case = sample()
    facts = build_facts(case)
    payload = build_payload(case, facts)
    user = payload["messages"][1]["content"]
    assert "eligible" in user
    assert "evidence_anchors" in user
    assert "min_primary_score" in user
    assert payload["messages"][0]["role"] == "system"


def test_call_model_returns_parsed_output(model_server: ModelState) -> None:
    case = sample()
    facts = build_facts(case)
    model_server.answer(build_output(facts))
    output, requests = call_model(case, facts, config=config(model_server))
    assert requests == 1
    assert model_server.requests == 1
    assert set(output) == {"summary", "tags", "annotations", "checklist"}
    body = model_server.last_body or {}
    assert body["model"] == "fixture-tagger"
    assert body["temperature"] == 0
    assert body["messages"][0]["role"] == "system"


def test_timeout_is_explicit(model_server: ModelState) -> None:
    case = sample()
    facts = build_facts(case)
    model_server.answer(build_output(facts))
    model_server.delay = 0.5
    with pytest.raises(ModelTimeout):
        call_model(case, facts, config=config(model_server, timeout=0.1))


def test_http_error_is_explicit(model_server: ModelState) -> None:
    case = sample()
    facts = build_facts(case)
    model_server.fail(503)
    with pytest.raises(ModelHTTPError):
        call_model(case, facts, config=config(model_server))


def test_empty_content_is_rejected(model_server: ModelState) -> None:
    case = sample()
    facts = build_facts(case)
    model_server.answer("   ")
    with pytest.raises(ModelOutputError):
        call_model(case, facts, config=config(model_server))


def test_parse_output_strips_fence_and_validates_keys() -> None:
    facts = build_facts(sample())
    payload = build_output(facts)
    fenced = "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
    assert parse_output(fenced)["summary"] == payload["summary"]
    broken = dict(payload)
    broken.pop("checklist")
    with pytest.raises(ModelOutputError):
        parse_output(json.dumps(broken, ensure_ascii=False))
    extra = dict(payload)
    extra["notes"] = []
    with pytest.raises(ModelOutputError):
        parse_output(json.dumps(extra, ensure_ascii=False))
    with pytest.raises(ModelOutputError):
        parse_output("[]")

