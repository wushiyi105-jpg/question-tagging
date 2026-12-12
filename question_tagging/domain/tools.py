"""Read-only evidence tools for question-tagging.

Each tool returns a deterministic observation plus its SHA-256. The planner can
inspect questions, candidates, objective flags, severities, difficulty bands and
sources, but it can never change the candidate pool, the flag codes or the
difficulty band.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from question_tagging.domain.spec import DIFFICULTIES, KNOWLEDGE_MAP

TOOL_VERSION = "1.0"
TOOL_STEP_LIMIT = 5
SEVERITIES = ("阻断", "提醒")
ISSUE_CODES = tuple(
    sorted(
        {
            "Q-AMB-KEY-MULTI",
            "Q-AMB-KEY-MISSING",
            "Q-AMB-OPTION-DUP",
            "Q-AMB-OPTION-SHAPE",
            "Q-AMB-NEG-CONFLICT",
            "Q-SCOPE-GRADE",
            "Q-SCOPE-STAGE",
            "Q-SCOPE-EXT",
        }
    )
)
TAXONOMY = {
    node["code"]: {**node, "subject": subject}
    for subject, nodes in KNOWLEDGE_MAP.items()
    for node in nodes
}


class ToolError(ValueError):
    """Unknown tool, bad arguments or unavailable object."""


class ToolNotFoundError(ToolError):
    """The requested tool is not registered."""


class ToolArgumentError(ToolError):
    """Arguments do not match the tool contract."""


def _sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_str(args: dict[str, Any], key: str) -> str:
    if key not in args:
        raise ToolArgumentError(f"missing argument: {key}")
    value = args[key]
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"argument {key} must be a non-empty string")
    return value.strip()


def _only(args: dict[str, Any], keys: tuple[str, ...]) -> None:
    extra = [key for key in args if key not in keys]
    if extra:
        raise ToolArgumentError(f"unexpected arguments: {sorted(extra)}")


class ToolRegistry:
    """Deterministic read-only view over programme facts and taxonomy."""

    def __init__(self, facts: dict[str, Any], source_refs: list[dict[str, Any]]) -> None:
        self.facts = facts
        self.source_refs = source_refs
        self._questions = {row["qid"]: row for row in facts["questions"]}
        self._flags = {
            flag["anchor"]: (row["qid"], flag)
            for row in facts["questions"]
            for flag in row["flags"]
        }
        self._tools: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
            "tagging_overview": (
                "总览：学科、年级、学段、题目/候选/映射/标记计数与问题、难度分布",
                self._tagging_overview,
            ),
            "question_detail": (
                "按 Q 题号读取题干、答案、选项、候选知识点、标记、数字与难度",
                self._question_detail,
            ),
            "candidate_detail": (
                "按题号与标签编码读取该候选的分值、命中词、学段、年级区间与是否可选",
                self._candidate_detail,
            ),
            "flag_detail": (
                "按证据锚点读取问题码、名称、严重度、依据、细节与所属题号",
                self._flag_detail,
            ),
            "severity_detail": (
                "按 阻断/提醒 读取被标记的题号、问题码、依据与处理结论",
                self._severity_detail,
            ),
            "difficulty_detail": (
                "按 基础/中等/较难 读取题号、难度分值与候选数",
                self._difficulty_detail,
            ),
            "source_lookup": (
                "按 S 序号读取来源名称与版本",
                self._source_lookup,
            ),
        }

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {"name": name, "description": desc}
            for name, (desc, _) in sorted(self._tools.items())
        ]

    def call(self, name: Any, args: Any) -> dict[str, Any]:
        if not isinstance(name, str) or name not in self._tools:
            raise ToolNotFoundError(f"unknown tool: {name!r}")
        if not isinstance(args, dict):
            raise ToolArgumentError("arguments must be an object")
        _, handler = self._tools[name]
        observation = handler(args)
        return {
            "tool": name,
            "args": args,
            "observation": observation,
            "observation_sha256": _sha(observation),
        }

    def _tagging_overview(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        facts = self.facts
        return {
            "subject": facts["subject"],
            "grade": facts["grade"],
            "stage": facts["stage"],
            "paper_type": facts["paper_type"],
            "counts": facts["counts"],
            "question_order": [
                {
                    "qid": row["qid"],
                    "type": row["type"],
                    "difficulty": row["difficulty"],
                    "required_verdict": row["required_verdict"],
                    "issue_codes": row["issue_codes"],
                    "max_severity": row["max_severity"],
                    "candidate_count": len(row["candidates"]),
                }
                for row in facts["questions"]
            ],
        }

    def _question_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        qid = _require_str(args, "qid")
        _only(args, ("qid",))
        row = self._questions.get(qid)
        if row is None:
            raise ToolArgumentError(f"unknown question: {qid}")
        return dict(row)

    def _candidate_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        qid = _require_str(args, "qid")
        code = _require_str(args, "tag_code")
        _only(args, ("qid", "tag_code"))
        row = self._questions.get(qid)
        if row is None:
            raise ToolArgumentError(f"unknown question: {qid}")
        candidate = next((item for item in row["candidates"] if item["code"] == code), None)
        if candidate is None:
            raise ToolArgumentError(f"question {qid} has no candidate {code}")
        node = TAXONOMY.get(code, {})
        return {
            "qid": qid,
            **candidate,
            "subject": node.get("subject", ""),
            "min_primary_score": row["min_primary_score"],
            "high_link_score": row["high_link_score"],
            "eligible": code in row["eligible"],
            "required_primary": row["required_primary"] == code,
        }

    def _flag_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        anchor = _require_str(args, "anchor")
        _only(args, ("anchor",))
        entry = self._flags.get(anchor)
        if entry is None:
            raise ToolArgumentError(f"unknown anchor: {anchor}")
        qid, flag = entry
        return {"qid": qid, **flag}

    def _severity_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        severity = _require_str(args, "severity")
        _only(args, ("severity",))
        if severity not in SEVERITIES:
            raise ToolArgumentError(f"unknown severity: {severity}")
        rows = []
        for question in self.facts["questions"]:
            flags = [flag for flag in question["flags"] if flag["severity"] == severity]
            if not flags:
                continue
            rows.append(
                {
                    "qid": question["qid"],
                    "stem": question["stem"],
                    "issue_codes": [flag["code"] for flag in flags],
                    "rule_refs": sorted({flag["rule_ref"] for flag in flags}),
                    "required_verdict": question["required_verdict"],
                    "anchors": [flag["anchor"] for flag in flags],
                }
            )
        return {"severity": severity, "count": len(rows), "questions": rows}

    def _difficulty_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        band = _require_str(args, "difficulty")
        _only(args, ("difficulty",))
        if band not in DIFFICULTIES:
            raise ToolArgumentError(f"unknown difficulty: {band}")
        rows = [
            {
                "qid": question["qid"],
                "difficulty_score": question["difficulty_score"],
                "option_count": question["option_count"],
                "candidate_count": len(question["candidates"]),
            }
            for question in self.facts["questions"]
            if question["difficulty"] == band
        ]
        return {"difficulty": band, "count": len(rows), "questions": rows}

    def _source_lookup(self, args: dict[str, Any]) -> dict[str, Any]:
        source_id = _require_str(args, "source_id")
        _only(args, ("source_id",))
        if not source_id.startswith("S") or not source_id[1:].isdigit():
            raise ToolArgumentError("source_id must look like S1")
        position = int(source_id[1:]) - 1
        if position < 0 or position >= len(self.source_refs):
            raise ToolArgumentError(f"unknown source: {source_id}")
        return {"source_id": source_id, **self.source_refs[position]}
