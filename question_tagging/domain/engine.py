"""Orchestration for question-tagging: intake → taxonomy facts → model → gates → sheet."""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from question_tagging.domain.facts import build_facts
from question_tagging.domain.gate import GateRejected, check_output, require_pass
from question_tagging.domain.model import (
    ModelConfig,
    Transport,
    call_model,
    chat_json,
    planner_messages,
    resolve_config,
)
from question_tagging.domain.plan import (
    PlanError,
    explain_trace,
    plan_summary,
    run_plan,
    validate_plan,
)
from question_tagging.domain.render import render_sheet
from question_tagging.domain.spec import (
    ARTIFACT_KIND,
    MODEL_TASK,
    CaseValidationError,
    canonical_digest,
    load_case,
    validate_case,
)

CST = timezone(timedelta(hours=8))
DRAFT_KEYS = (
    "schema_version",
    "case_id",
    "title",
    "artifact_kind",
    "model_task",
    "input_sha256",
    "hard_fact_summary",
    "source_refs",
)


def now_text() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def _digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    """Stage-A compatible draft: validated shell with program facts, no model output."""
    validate_case(case)
    facts = build_facts(case)
    counts = facts["counts"]
    return {
        "schema_version": "0.2",
        "case_id": case["case_id"].strip(),
        "title": case["title"].strip(),
        "status": "model_pending",
        "stage": "bootstrap",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "hard_fact_summary": {
            "questions": counts["questions"],
            "candidates": counts["candidates"],
            "mapped_questions": counts["mapped_questions"],
            "unmapped_questions": counts["unmapped_questions"],
            "flagged_questions": counts["flagged_questions"],
            "blocking_questions": counts["blocking_questions"],
            "tag_coverage_rate": counts["tag_coverage_rate"],
        },
        "source_refs": [
            {"name": item["name"].strip(), "version": item["version"].strip()}
            for item in case["sources"]
        ],
        "notice": (
            "阶段 A 仅完成输入校验与候选知识点、歧义、超纲线索测算；"
            "主标签选择与批注必须由运行时模型生成并通过规则复核。"
        ),
    }


def _model_meta_for_final(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": str(meta.get("model", "")),
        "http_requests": int(meta.get("http_requests", 0)),
        "temperature": meta.get("temperature", 0),
    }


def _final_sha(review: dict[str, Any]) -> str:
    return _digest(
        {
            "input": review["input_sha256"],
            "facts": review["hard_facts_sha256"],
            "original": review["original_output_sha256"],
            "output": review["model_output_sha256"],
            "plan": review.get("plan_sha256", ""),
            "edited": bool(review.get("edited")),
            "gate": bool(review["gate"]["passed"]),
            "stage": review["stage"],
            "model_meta": _model_meta_for_final(review.get("model_meta") or {}),
        }
    )


def _assemble(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    report: dict[str, Any],
    *,
    stage: str,
    plan: dict[str, Any] | None = None,
    model_meta: dict[str, Any] | None = None,
    original_output: dict[str, Any] | None = None,
    model_output: dict[str, Any] | None = None,
    edited: bool = False,
    edit_log: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if stage not in {"B", "C"}:
        raise ValueError("stage 必须是 B 或 C")
    if stage == "B" and plan is not None:
        raise ValueError("B 阶段不允许证据规划，直接四键生成")
    if stage == "C" and plan is None:
        raise ValueError("C 阶段必须携带证据规划")
    draft = build_draft(case)
    original = copy.deepcopy(output if original_output is None else original_output)
    current = copy.deepcopy(output if model_output is None else model_output)
    original_sha = _digest(original)
    current_sha = _digest(current)
    plan_sha = _digest(plan) if plan is not None else ""
    meta = copy.deepcopy(model_meta or {})
    review: dict[str, Any] = {
        "schema_version": draft["schema_version"],
        "case_id": draft["case_id"],
        "title": draft["title"],
        "status": "validated",
        "stage": stage,
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": draft["input_sha256"],
        "hard_facts_sha256": _digest(facts),
        "original_output_sha256": original_sha,
        "model_output_sha256": current_sha,
        "edited_output_sha256": current_sha if edited else "",
        "plan_sha256": plan_sha,
        "final_sha256": "",
        "edited": edited,
        "created_at": now_text(),
        "source_refs": draft["source_refs"],
        "hard_fact_summary": draft["hard_fact_summary"],
        "case": copy.deepcopy(case),
        "hard_facts": copy.deepcopy(facts),
        "original_output": original,
        "model_output": current,
        "edit_log": copy.deepcopy(edit_log or []),
        "agent_plan": copy.deepcopy(plan),
        "gate": copy.deepcopy(report),
        "model_meta": meta,
    }
    if meta:
        review["model_meta_sha256"] = _digest(meta)
    review["final_sha256"] = _final_sha(review)
    review["review_id"] = f"QT-{review['final_sha256'][:12].upper()}"
    review["sheet_markdown"] = render_sheet(review)
    return review


def run_review(
    case: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    validate_case(case)
    facts = build_facts(case)
    cfg = config if config is not None else resolve_config()
    output, requests = call_model(case, facts, config=cfg, transport=transport)
    report = check_output(output, facts)
    require_pass(report)
    meta = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": requests,
        "temperature": 0,
    }
    return _assemble(case, facts, output, report, stage="B", model_meta=meta)


def planner_decider(
    case: dict[str, Any],
    facts: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> tuple[Any, dict[str, int]]:
    """Return a tool-or-final callback and a mutable request counter."""
    cfg = config if config is not None else resolve_config()
    counters = {"requests": 0}

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        counters["requests"] += 1
        return chat_json(
            planner_messages(case, facts, state, trace),
            config=cfg,
            transport=transport,
        )

    return decide, counters


def run_agent_review(
    case: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """Tool-or-final agent run: evidence tools first, then the gated final sheet."""
    validate_case(case)
    facts = build_facts(case)
    source_refs = build_draft(case)["source_refs"]
    cfg = config if config is not None else resolve_config()
    decide, counters = planner_decider(case, facts, config=cfg, transport=transport)
    output, trace = run_plan(facts, source_refs, decide)
    validate_plan(trace, output, facts, source_refs)
    report = check_output(output, facts)
    require_pass(report)
    plan = {
        **plan_summary(trace),
        "trace": trace,
        "explanation": explain_trace(trace),
    }
    meta = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": counters["requests"],
        "temperature": 0,
    }
    return _assemble(case, facts, output, report, stage="C", plan=plan, model_meta=meta)


def _normal_tags(tags: Any) -> list[dict[str, Any]]:
    if not isinstance(tags, list) or not all(isinstance(item, dict) for item in tags):
        raise ValueError("tags 必须是对象数组")
    return [
        {
            "qid": str(item.get("qid", "")),
            "primary_tag": str(item.get("primary_tag", "")),
            "secondary_tags": [str(value) for value in item.get("secondary_tags", [])],
            "confidence": str(item.get("confidence", "")),
            "difficulty": str(item.get("difficulty", "")),
            "rationale": str(item.get("rationale", "")),
        }
        for item in tags
    ]


def apply_edits(
    review: dict[str, Any], tags: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Edit only tags; preserve the original model output and record before/after."""
    if review.get("status") == "confirmed":
        raise ValueError("已确认的批注稿不可再改写")
    _verify_review(review)
    if tags is None:
        return review
    base = copy.deepcopy(review["model_output"])
    output = copy.deepcopy(base)
    output["tags"] = _normal_tags(tags)
    if output == base:
        return review
    report = check_output(output, review["hard_facts"])
    require_pass(report)
    edit_log = [
        {
            "field": "tags",
            "before": copy.deepcopy(base["tags"]),
            "after": copy.deepcopy(output["tags"]),
        }
    ]
    edited = copy.deepcopy(review)
    edited["status"] = "validated"
    edited["edited"] = True
    edited["model_output"] = output
    edited["model_output_sha256"] = _digest(output)
    edited["edited_output_sha256"] = _digest(output)
    edited["edit_log"] = edit_log
    edited["gate"] = report
    edited["updated_at"] = now_text()
    edited["final_sha256"] = _final_sha(edited)
    edited["review_id"] = f"QT-{edited['final_sha256'][:12].upper()}"
    edited["sheet_markdown"] = render_sheet(edited)
    _verify_review(edited)
    return edited


def _verify_review(review: dict[str, Any]) -> None:
    """Recompute the entire record from case, original output and tag edit log."""
    if not isinstance(review, dict):
        raise ValueError("复核记录必须是对象")
    case = review.get("case")
    if not isinstance(case, dict):
        raise ValueError("复核记录缺少原始 case，拒绝确认")
    validate_case(case)
    draft = build_draft(case)
    facts = build_facts(case)
    for key in DRAFT_KEYS:
        expected = draft[key]
        actual = review.get(key)
        if actual != expected:
            raise ValueError(f"{key} 与原始 case 重算结果不一致，拒绝确认")
    if review.get("hard_facts") != facts:
        raise ValueError("硬事实正文与原始 case 重算结果不一致，拒绝确认")
    if review.get("hard_facts_sha256") != _digest(facts):
        raise ValueError("硬事实摘要与正文不一致，拒绝确认")
    if review.get("status") not in {"validated", "confirmed"}:
        raise ValueError("复核状态非法，拒绝确认")
    stage = review.get("stage")
    if stage not in {"B", "C"}:
        raise ValueError("阶段必须是 B 或 C，拒绝确认")
    plan = review.get("agent_plan")
    if stage == "B" and plan is not None:
        raise ValueError("B 阶段不允许证据规划，拒绝确认")
    if stage == "C" and not isinstance(plan, dict):
        raise ValueError("C 阶段缺少证据规划，拒绝确认")

    original = review.get("original_output")
    current = review.get("model_output")
    if not isinstance(original, dict) or not isinstance(current, dict):
        raise ValueError("复核记录缺少原模型稿或当前稿，拒绝确认")
    original_sha = _digest(original)
    current_sha = _digest(current)
    if review.get("original_output_sha256") != original_sha:
        raise ValueError("原模型稿摘要不一致，拒绝确认")
    if review.get("model_output_sha256") != current_sha:
        raise ValueError("当前稿摘要不一致，拒绝确认")
    require_pass(check_output(original, facts))
    current_gate = check_output(current, facts)
    require_pass(current_gate)

    edited = bool(review.get("edited"))
    edit_log = review.get("edit_log")
    if not edited:
        if current != original:
            raise ValueError("未标记编辑但当前稿与原模型稿不同，拒绝确认")
        if edit_log not in (None, []):
            raise ValueError("未标记编辑但存在编辑日志，拒绝确认")
        if review.get("edited_output_sha256") not in (None, ""):
            raise ValueError("未标记编辑但存在编辑终稿摘要，拒绝确认")
    else:
        if not isinstance(edit_log, list) or len(edit_log) != 1:
            raise ValueError("编辑日志缺失或格式非法，拒绝确认")
        entry = edit_log[0]
        if not isinstance(entry, dict) or entry.get("field") != "tags":
            raise ValueError("编辑日志字段非法，拒绝确认")
        if entry.get("before") != original.get("tags"):
            raise ValueError("编辑日志的 before 与原模型稿不一致，拒绝确认")
        if entry.get("after") != current.get("tags"):
            raise ValueError("编辑日志的 after 与当前稿不一致，拒绝确认")
        replayed = copy.deepcopy(original)
        replayed["tags"] = copy.deepcopy(entry["after"])
        if replayed != current:
            raise ValueError("编辑日志无法从原模型稿重放为当前稿，拒绝确认")
        if review.get("edited_output_sha256") != current_sha:
            raise ValueError("编辑终稿摘要不一致，拒绝确认")

    plan_sha = ""
    if plan is not None:
        trace = plan.get("trace")
        if not isinstance(trace, list):
            raise ValueError("证据规划轨迹缺失，拒绝确认")
        validate_plan(trace, original, facts, review["source_refs"])
        expected_plan = {
            **plan_summary(trace),
            "trace": trace,
            "explanation": explain_trace(trace),
        }
        if plan != expected_plan:
            raise ValueError("证据规划摘要、解释或轨迹不一致，拒绝确认")
        plan_sha = _digest(plan)
    if review.get("plan_sha256") != plan_sha:
        raise ValueError("证据规划摘要不一致，拒绝确认")

    meta = review.get("model_meta")
    if not isinstance(meta, dict):
        raise ValueError("模型调用信息缺失，拒绝确认")
    if review.get("model_meta_sha256") != _digest(meta):
        raise ValueError("模型调用信息摘要不一致，拒绝确认")
    if review.get("gate") != current_gate:
        raise ValueError("门禁记录与当前稿复算结果不一致，拒绝确认")

    expected_final = _final_sha(review)
    if review.get("final_sha256") != expected_final:
        raise ValueError("内容摘要与确认记录不一致，拒绝确认")
    if review.get("review_id") != f"QT-{expected_final[:12].upper()}":
        raise ValueError("复核编号与 final 摘要不一致，拒绝确认")
    if review.get("sheet_markdown") != render_sheet(review):
        raise ValueError("Markdown 与当前复核内容不一致，拒绝确认")


def confirm_review(review: dict[str, Any]) -> dict[str, Any]:
    _verify_review(review)
    if review.get("status") == "confirmed":
        return copy.deepcopy(review)
    confirmed = copy.deepcopy(review)
    confirmed["status"] = "confirmed"
    confirmed["confirmed_at"] = now_text()
    confirmed["sheet_markdown"] = render_sheet(confirmed)
    _verify_review(confirmed)
    return confirmed


__all__ = [
    "CaseValidationError",
    "GateRejected",
    "PlanError",
    "apply_edits",
    "build_draft",
    "confirm_review",
    "load_case",
    "now_text",
    "planner_decider",
    "run_agent_review",
    "run_review",
]