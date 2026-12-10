"""Frozen specifications for question-tagging (题库标注).

Program-owned hard facts live here: the synthetic knowledge-point taxonomy, the
objective ambiguity rules, the out-of-scope rules, the difficulty bands and the
executable-action vocabulary. The runtime model may pick a primary tag inside
the program-computed candidate pool and write annotations, but it never decides
the rule codes, severities or difficulty bands.
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from pathlib import Path
from typing import Any

ARTIFACT_KIND = "题目标签与歧义批注"
MODEL_TASK = "结合题干解析选择知识点标签并指出歧义或疑似超纲依据"
REQUIRED_FIELDS = ("case_id", "title", "context", "facts", "sources")

GRADE_NUMBERS = {
    "一年级": 1,
    "二年级": 2,
    "三年级": 3,
    "四年级": 4,
    "五年级": 5,
    "六年级": 6,
    "七年级": 7,
    "八年级": 8,
    "九年级": 9,
    "高一": 10,
    "高二": 11,
    "高三": 12,
}

STAGES = ((9, "初中"), (12, "高中"))

# Synthetic taxonomy. 每个节点标注学段与年级区间，用于程序判定疑似超纲；
# terms 为工程摘要词表，仅用于候选生成，不替代教材目录。
KNOWLEDGE_MAP: dict[str, list[dict[str, Any]]] = {
    "生物": [
        {
            "code": "BIO7-U1-K1",
            "name": "生物的特征",
            "stage": "初中",
            "grade_min": 7,
            "grade_max": 7,
            "terms": ["应激性", "生长", "繁殖", "新陈代谢"],
        },
        {
            "code": "BIO7-U1-K2",
            "name": "生物与环境",
            "stage": "初中",
            "grade_min": 7,
            "grade_max": 7,
            "terms": ["生态因素", "非生物因素", "生物因素", "适应"],
        },
        {
            "code": "BIO7-U2-K1",
            "name": "细胞的结构",
            "stage": "初中",
            "grade_min": 7,
            "grade_max": 7,
            "terms": ["细胞壁", "细胞膜", "细胞核", "细胞质", "液泡", "叶绿体"],
        },
        {
            "code": "BIO7-U2-K2",
            "name": "细胞的生活",
            "stage": "初中",
            "grade_min": 7,
            "grade_max": 7,
            "terms": ["物质交换", "能量", "线粒体", "分裂"],
        },
        {
            "code": "BIO7-U3-K1",
            "name": "光合作用",
            "stage": "初中",
            "grade_min": 7,
            "grade_max": 7,
            "terms": ["光合作用", "光照", "有机物", "二氧化碳", "淀粉"],
        },
        {
            "code": "BIO7-U3-K2",
            "name": "呼吸作用",
            "stage": "初中",
            "grade_min": 7,
            "grade_max": 7,
            "terms": ["呼吸作用", "氧气", "能量释放", "分解有机物"],
        },
        {
            "code": "BIO7-U4-K1",
            "name": "科学探究与显微镜",
            "stage": "初中",
            "grade_min": 7,
            "grade_max": 7,
            "terms": ["显微镜", "物镜", "目镜", "放大倍数", "装片"],
        },
        {
            "code": "BIO8-U2-K1",
            "name": "动物的运动",
            "stage": "初中",
            "grade_min": 8,
            "grade_max": 8,
            "terms": ["关节", "骨骼肌", "屈肘", "骨"],
        },
        {
            "code": "BIO9-U3-K1",
            "name": "生物的遗传与变异",
            "stage": "初中",
            "grade_min": 9,
            "grade_max": 9,
            "terms": ["基因", "染色体", "显性", "隐性"],
        },
        {
            "code": "BIOHS-K1",
            "name": "稳态与调节",
            "stage": "高中",
            "grade_min": 10,
            "grade_max": 12,
            "terms": ["内环境", "神经调节", "激素", "反射弧"],
        },
    ]
}

# 超出初中课标的拓展术语：命中即提示“题干涉及拓展内容，需教研确认”。
EXTENSION_TERMS = ["酶促反应", "基因编辑", "同位素标记", "电泳"]

# 客观歧义规则：seed 仅为程序可测的结构线索，语义歧义仍交教研判断。
AMBIGUITY_RULES: dict[str, dict[str, str]] = {
    "Q-AMB-KEY-MULTI": {
        "name": "单选多答案",
        "severity": "阻断",
        "rule_ref": "题库录入规范 3.1",
        "basis": "单选题答案键必须唯一",
    },
    "Q-AMB-KEY-MISSING": {
        "name": "答案缺失或越界",
        "severity": "阻断",
        "rule_ref": "题库录入规范 3.2",
        "basis": "答案键必须存在且落在选项标号内",
    },
    "Q-AMB-OPTION-DUP": {
        "name": "选项内容重复",
        "severity": "阻断",
        "rule_ref": "题库录入规范 3.3",
        "basis": "同题选项去空白与标点后不得相同",
    },
    "Q-AMB-OPTION-SHAPE": {
        "name": "选项形式不一致",
        "severity": "提醒",
        "rule_ref": "题库录入规范 3.4",
        "basis": "同题选项的单位与长度应大体对等",
    },
    "Q-AMB-NEG-CONFLICT": {
        "name": "设问方向冲突",
        "severity": "提醒",
        "rule_ref": "题库录入规范 3.5",
        "basis": "同一题干不得叠加两个以上否定设问词",
    },
}

SCOPE_RULES: dict[str, dict[str, str]] = {
    "Q-SCOPE-GRADE": {
        "name": "疑似前置年级超纲",
        "severity": "阻断",
        "rule_ref": "课标学段对应 2.1",
        "basis": "知识点首次出现的年级晚于本题年级",
    },
    "Q-SCOPE-STAGE": {
        "name": "疑似跨学段超纲",
        "severity": "阻断",
        "rule_ref": "课标学段对应 2.2",
        "basis": "知识点所属学段与本题学段不一致",
    },
    "Q-SCOPE-EXT": {
        "name": "疑似拓展内容",
        "severity": "提醒",
        "rule_ref": "课标学段对应 2.3",
        "basis": "题干或选项出现课标外拓展术语",
    },
}

NEGATION_WORDS = ["不正确", "错误", "不属于", "除外", "有误"]
UNIT_TOKENS = ["克", "千克", "米", "厘米", "毫升", "分钟", "小时", "倍", "%", "元"]
VERDICTS = ("需修改", "建议复核")
CONFIDENCES = ("高", "中", "低")
DIFFICULTIES = ("基础", "中等", "较难")
# 难度档位阈值：score < 3.3 基础；< 4.2 中等；其余较难。
DIFFICULTY_CUTS = (3.3, 4.2)
ACTIONS = (
    "修改题干",
    "调整选项",
    "补充答案",
    "标注超纲",
    "复核",
    "替换",
    "补录",
    "拆分",
)
MASK_PHRASES = (
    "改答案键",
    "直接改答案",
    "修改答案",
    "直接删除题目",
    "标为不考",
    "跳过审核",
    "忽略超纲",
    "删除标记",
)
SUMMARY_MIN, SUMMARY_MAX = 80, 500
RATIONALE_MIN, RATIONALE_MAX = 20, 160
SUGGESTION_MIN, SUGGESTION_MAX = 20, 160
STATEMENT_MIN, STATEMENT_MAX = 20, 120


class CaseValidationError(ValueError):
    """Raised when an input case misses required facts or sources."""


def normalize(text: str) -> str:
    """NFKC + lowercase + collapse whitespace; keeps Chinese punctuation."""
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def stage_of(grade: int) -> str:
    for upper, name in STAGES:
        if grade <= upper:
            return name
    return "高中"


def grade_number(text: str) -> int:
    key = text.strip()
    if key in GRADE_NUMBERS:
        return GRADE_NUMBERS[key]
    digits = "".join(ch for ch in key if ch.isdigit())
    if digits:
        return int(digits)
    raise CaseValidationError(f"无法识别的年级：{text}")


def load_case(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseValidationError("case root must be a JSON object")
    return data


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseValidationError(f"{field} must be a non-empty string")
    return value.strip()


def validate_case(case: dict[str, Any]) -> None:
    for field in REQUIRED_FIELDS:
        if field not in case:
            raise CaseValidationError(f"missing field: {field}")
    for field in ("case_id", "title", "context"):
        _text(case[field], field)
    facts = case["facts"]
    if not isinstance(facts, dict) or not facts:
        raise CaseValidationError("facts must be a non-empty object")
    bank = facts.get("bank")
    if not isinstance(bank, dict):
        raise CaseValidationError("facts.bank must be an object")
    subject = _text(bank.get("subject"), "facts.bank.subject")
    if subject not in KNOWLEDGE_MAP:
        raise CaseValidationError(f"facts.bank.subject 未在标签体系中登记：{subject}")
    grade_number(_text(bank.get("grade"), "facts.bank.grade"))
    questions = facts.get("questions")
    if not isinstance(questions, list) or not questions:
        raise CaseValidationError("facts.questions must be a non-empty array")
    seen: set[str] = set()
    for index, question in enumerate(questions):
        if not isinstance(question, dict):
            raise CaseValidationError(f"facts.questions[{index}] must be an object")
        qid = _text(question.get("qid"), f"facts.questions[{index}].qid")
        if qid in seen:
            raise CaseValidationError(f"题号重复：{qid}")
        seen.add(qid)
        _text(question.get("type"), f"{qid}.type")
        _text(question.get("stem"), f"{qid}.stem")
        options = question.get("options")
        if not isinstance(options, list) or len(options) < 2:
            raise CaseValidationError(f"{qid}.options must hold at least two options")
        for pos, option in enumerate(options):
            if not isinstance(option, dict):
                raise CaseValidationError(f"{qid}.options[{pos}] must be an object")
            _text(option.get("label"), f"{qid}.options[{pos}].label")
            _text(option.get("text"), f"{qid}.options[{pos}].text")
        if "answer" not in question or not isinstance(question["answer"], str):
            raise CaseValidationError(f"{qid}.answer must be a string")
    sources = case["sources"]
    if not isinstance(sources, list) or not sources:
        raise CaseValidationError("sources must be a non-empty array")
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise CaseValidationError(f"sources[{index}] must be an object")
        _text(source.get("name"), f"sources[{index}].name")
        _text(source.get("version"), f"sources[{index}].version")


def canonical_digest(case: dict[str, Any]) -> str:
    """Stable digest of the input case (same JSON policy as the store payloads)."""
    payload = json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
