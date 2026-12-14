"""Runtime model client for question-tagging.

The model reads the program-computed candidate pool and picks the primary tag,
then writes the ambiguity annotations. Missing configuration, timeouts, non-2xx
responses and malformed output fail loudly; no sheet is built from a fake answer.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

SYSTEM_PROMPT = """你是题库运营的知识点标注助手。程序已依据合成标签体系为每道题算出候选知识点
（含分值、命中词、学段与年级区间）、主标签分数下限、难度档位，以及客观歧义与疑似超纲线索
（含问题码、严重度、依据与证据锚点）。

你只做程序做不到的三件事：
1. 在候选池内选定每道题的主标签（候选分不低于下限者为可选，只能从这些里选）；
2. 为每道被程序标记的题写一条可执行的歧义处理建议；
3. 为用到的每个主标签写一条教研可执行的标注提示。

硬性规则：
- 每道题必须恰好给出一条 tags；候选池为空时 primary_tag 必须为空字符串，secondary_tags 必须为空；
- secondary_tags 必须等于该题“高关联候选”去掉主标签后的全部编码，顺序按分值降序，不得增减；
- difficulty 必须等于程序给出的难度档位，不得自行改写；confidence 只取 高/中/低；
- rationale 必须引用该题的命中词（无候选时引用题干开头若干字），并写明题号；
- annotations 只能覆盖被程序标记的题，issue_codes 必须与程序完全一致，verdict 必须取程序要求值；
- evidence_refs 必须严格等于程序给出的证据锚点；
- suggestion 必须给出可执行动作（修改题干、调整选项、补充答案、标注超纲、复核、替换、补录、拆分），
  不得建议改答案键、删题、标为不考、跳过审核或忽略超纲来掩盖问题；
- 数字只能引用本题已有的数字，不得新增；不得引用其他题的数字。

只输出一个 JSON 对象，不要 Markdown 代码块，键固定为：
{
  "summary": "80-500 字综述：本批标注范围、知识点分布、歧义与超纲面、处理口径",
  "tags": [
    {"qid": "Q01", "primary_tag": "BIO7-U1-K1", "secondary_tags": ["BIO7-U2-K1"],
     "confidence": "高", "difficulty": "基础",
     "rationale": "20-160 字，引用命中词并说明选这个主标签的理由"}
  ],
  "annotations": [
    {"qid": "Q07", "issue_codes": ["Q-AMB-KEY-MULTI"], "verdict": "需修改",
     "suggestion": "20-160 字可执行处理建议", "evidence_refs": ["Q07:Q-AMB-KEY-MULTI"]}
  ],
  "checklist": [
    {"tag_code": "BIO7-U1-K1", "statement": "20-120 字教研可执行提示"}
  ]
}
tags 必须恰好覆盖全部题目；annotations 必须恰好覆盖全部被标记的题；
checklist 必须恰好覆盖 tags 中出现的全部非空主标签。"""


PLANNER_SYSTEM = """你是题库运营的知识点标注规划器。
必须遵循 tool-or-final 协议，每次只输出一个 JSON 对象。
允许两种动作，键集必须精确匹配：
1. 查证据：{"action":"tool","tool":"工具名","args":{...},"reason":"为什么现在查它"}
2. 收口：{"action":"final","output":{四个正式键},"reason":"为什么证据已足够"}

规则：
- 最多 5 步；final 之前必须至少成功调用一个只读工具，不能凭记忆直接收口。
- 工具只读，返回题目、候选知识点、问题码、严重度、难度与来源；不得要求修改这些事实。
- final 的 output 必须与直接标注任务同一 schema，且只能基于工具实际返回的证据。
- 不得建议改答案键、删题、标为不考或跳过审核来掩盖问题。
- 只输出 JSON，不要 Markdown 代码块，不要解释文本。

final output 固定四键：
{
  "summary": "80-500 字综述：本批标注范围、知识点分布、歧义与超纲面、处理口径",
  "tags": [
    {"qid": "Q01", "primary_tag": "BIO7-U1-K1", "secondary_tags": ["BIO7-U2-K1"],
     "confidence": "高", "difficulty": "基础",
     "rationale": "20-160 字，引用命中词并说明选这个主标签的理由"}
  ],
  "annotations": [
    {"qid": "Q07", "issue_codes": ["Q-AMB-KEY-MULTI"], "verdict": "需修改",
     "suggestion": "20-160 字可执行处理建议", "evidence_refs": ["Q07:Q-AMB-KEY-MULTI"]}
  ],
  "checklist": [
    {"tag_code": "BIO7-U1-K1", "statement": "20-120 字教研可执行提示"}
  ]
}
tags 必须恰好覆盖全部题目；annotations 必须恰好覆盖全部被标记的题；
checklist 必须恰好覆盖 tags 中出现的全部非空主标签。"""


class ModelError(RuntimeError):
    """Base class for explicit model failures."""


class ModelNotConfigured(ModelError):
    """Raised when base url / model name are absent."""


class ModelTimeout(ModelError):
    """Raised when the model call exceeds the configured timeout."""


class ModelHTTPError(ModelError):
    """Raised on non-2xx model responses."""


class ModelOutputError(ModelError):
    """Raised when the model answer is not the required JSON object."""


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str
    timeout: float


class Transport(Protocol):
    def post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        """Return the decoded JSON response body."""


def config_from_env(env: dict[str, str] | None = None) -> ModelConfig:
    source = os.environ if env is None else env
    base_url = (source.get("LLM_BASE_URL") or "").strip().rstrip("/")
    model = (source.get("LLM_MODEL") or "").strip()
    if not base_url or not model:
        raise ModelNotConfigured("LLM_BASE_URL 与 LLM_MODEL 必须配置；未配置时不会生成正式结果")
    timeout = float(source.get("LLM_TIMEOUT_SECONDS") or 30)
    return ModelConfig(
        base_url=base_url,
        model=model,
        api_key=source.get("LLM_API_KEY", ""),
        timeout=timeout,
    )


def resolve_config() -> ModelConfig:
    """Resolve the live environment/SQLite configuration at call time."""
    from question_tagging.domain import ai_settings

    return ai_settings.effective_config()


class HttpTransport:
    """httpx transport; one attempt, no silent retries."""

    def __init__(self, timeout: float) -> None:
        self._timeout = timeout

    def post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ModelTimeout(f"模型调用超时（{self._timeout}s）") from exc
        except httpx.HTTPError as exc:
            raise ModelHTTPError(f"模型调用失败：{exc}") from exc
        if response.status_code >= 400:
            raise ModelHTTPError(f"模型返回 HTTP {response.status_code}: {response.text[:200]}")
        try:
            return response.json()
        except ValueError as exc:
            raise ModelOutputError("模型响应不是 JSON") from exc


def model_facts(facts: dict[str, Any]) -> dict[str, Any]:
    return {
        "subject": facts["subject"],
        "grade": facts["grade"],
        "paper_type": facts["paper_type"],
        "counts": facts["counts"],
        "questions": [
            {
                "qid": item["qid"],
                "type": item["type"],
                "stem": item["stem"],
                "answer": item["answer"],
                "option_count": item["option_count"],
                "numerals": item["numerals"],
                "candidates": item["candidates"],
                "min_primary_score": item["min_primary_score"],
                "eligible": item["eligible"],
                "high_link": item["high_link"],
                "difficulty": item["difficulty"],
                "issue_codes": item["issue_codes"],
                "required_verdict": item["required_verdict"],
                "evidence_anchors": item["evidence_anchors"],
                "flags": item["flags"],
            }
            for item in facts["questions"]
        ],
    }


def build_payload(case: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    user_payload = {
        "case_id": case["case_id"],
        "context": case["context"],
        "facts": model_facts(facts),
    }
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": "以下为唯一事实来源，请按系统提示输出 JSON：\n"
                + json.dumps(user_payload, ensure_ascii=False, sort_keys=True),
            },
        ]
    }


def _extract_content(response: dict[str, Any]) -> str:
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelOutputError("模型响应缺少 choices[0].message.content") from exc
    if not isinstance(content, str) or not content.strip():
        raise ModelOutputError("模型返回了空内容")
    return content.strip()


def _strip_fence(text: str) -> str:
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def parse_output(text: str) -> dict[str, Any]:
    body = _strip_fence(text)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"模型输出不是合法 JSON：{exc.msg}") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("模型输出必须是 JSON 对象")
    expected = {"summary", "tags", "annotations", "checklist"}
    missing = expected - set(data)
    extra = set(data) - expected
    if missing:
        raise ModelOutputError(f"模型输出缺少键：{sorted(missing)}")
    if extra:
        raise ModelOutputError(f"模型输出包含未知键：{sorted(extra)}")
    if not isinstance(data["summary"], str):
        raise ModelOutputError("summary 必须是字符串")
    for key in ("tags", "annotations", "checklist"):
        if not isinstance(data[key], list):
            raise ModelOutputError(f"{key} 必须是数组")
    return data


def call_model(
    case: dict[str, Any],
    facts: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> tuple[dict[str, Any], int]:
    """Return (parsed_output, http_requests)."""
    cfg = config or resolve_config()
    client = transport or HttpTransport(cfg.timeout)
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    body = client.post(
        f"{cfg.base_url}/chat/completions",
        headers,
        {
            "model": cfg.model,
            "temperature": 0,
            "messages": build_payload(case, facts)["messages"],
        },
    )
    return parse_output(_extract_content(body)), 1


def _json_object(text: str) -> dict[str, Any]:
    body = _strip_fence(text)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"模型输出不是合法 JSON：{exc.msg}") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("模型输出必须是 JSON 对象")
    return data


def chat_json(
    messages: list[dict[str, str]],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """One model decision; no hidden retries."""
    cfg = config or resolve_config()
    client = transport or HttpTransport(cfg.timeout)
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    body = client.post(
        f"{cfg.base_url}/chat/completions",
        headers,
        {"model": cfg.model, "temperature": 0, "messages": messages},
    )
    return _json_object(_extract_content(body))


def planner_messages(
    case: dict[str, Any],
    facts: dict[str, Any],
    state: dict[str, Any],
    trace: list[dict[str, Any]],
) -> list[dict[str, str]]:
    history = [
        {
            "step": item.get("step"),
            "action": item.get("action"),
            "tool": item.get("tool"),
            "args": item.get("args"),
            "reason": item.get("reason"),
            "ok": item.get("ok"),
            "observation": item.get("observation"),
            "observation_sha256": item.get("observation_sha256"),
            "error": item.get("error"),
        }
        for item in trace
        if item.get("action") == "tool"
    ]
    payload = {
        "case_id": case["case_id"],
        "context": case["context"],
        "step": state["step"],
        "tools": state["tools"],
        "facts": model_facts(facts),
        "previous_steps": history,
    }
    return [
        {"role": "system", "content": PLANNER_SYSTEM},
        {
            "role": "user",
            "content": (
                "以下为唯一证据。请决定下一步：查一个工具，或证据足够时输出 final。\n"
                + json.dumps(payload, ensure_ascii=False, sort_keys=True)
            ),
        },
    ]


def probe_model(
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    cfg = config or resolve_config()
    data = chat_json(
        [{"role": "user", "content": "只输出一个 JSON 对象：{\"ok\": true}"}],
        config=cfg,
        transport=transport,
    )
    if data.get("ok") is not True:
        raise ModelOutputError("探测响应缺少 ok=true")
    return {"status": "ok", "model": cfg.model, "base_url": cfg.base_url}
