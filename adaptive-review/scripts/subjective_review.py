"""Offline point-by-point review. Text matching proves provenance, never meaning."""
from decimal import Decimal, InvalidOperation
from graphlib import CycleError, TopologicalSorter
import re

from validate_progress import check

# Only fold full-width ASCII. In particular do not drop signs, units or negation.
WIDTH = str.maketrans({i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)})
CONTEXT = re.compile(r"不|未|并非|无|否认|但|然而|除非|反例|错误|相反|\b(?:not|never|no|except|but|false)\b", re.I)
LABEL = re.compile(r"[A-Za-z0-9_-]{1,64}")


def fields(value, required, optional=()):
    check(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
          "复核字段缺失或包含未定义字段")


def text(value):
    return isinstance(value, str) and bool(value.strip())


def label(value):
    return isinstance(value, str) and bool(LABEL.fullmatch(value))


def normalized(raw):
    """Return normalized characters and their half-open spans in the original string."""
    chars, spans = [], []
    for i, char in enumerate(raw):
        if char.isspace():
            if chars and chars[-1] == " ":
                spans[-1] = (spans[-1][0], i + 1)
                continue
            char = " "
        chars.append(char.translate(WIDTH))
        spans.append((i, i + 1))
    return "".join(chars), spans


def locate(index, quote, start=None):
    check(text(quote), "命中缺少原答引文，需复核")
    source, mapping = index
    needle = normalized(quote.strip())[0]
    offset = source.find(needle)
    if start is not None:
        check(type(start) is int and start >= 0, "引用位置无效")
        while offset >= 0 and mapping[offset][0] != start:
            offset = source.find(needle, offset + 1)
    elif offset >= 0:
        check(source.find(needle, offset + 1) < 0, "引文有多处匹配，须指定原答起始位置")
    check(offset >= 0, "引文与原答不符，拒绝写入并转复核")
    end = offset + len(needle)
    # A clipped numeric token can reverse the meaning of a correct literal.
    if needle[0].isdigit() and offset:
        left = source[:offset].rstrip()
        check(not left.endswith(("+", "-", "−", "±", ".")) and not source[offset-1].isdigit(),
              "数值引文截断了符号或数字，需复核")
    if needle[-1].isdigit() and end < len(source):
        check(not source[end].isdigit() and not re.match(r"[.][0-9]", source[end:]),
              "数值引文不完整，需复核")
    return [mapping[offset][0], mapping[end - 1][1]]


def amount(value):
    check(type(value) in (int, float), "分值须为数字")
    try:
        dec = Decimal(str(value))
    except (ValueError, InvalidOperation):
        raise ValueError("无效分值") from None
    check(dec.is_finite() and 0 < dec <= 10**9 and dec.as_tuple().exponent >= -6, "采分点分值越界或精度过高")
    return dec


def validate_rubric(rubric, quiz, question):
    fields(rubric, ("quiz_id", "quiz_revision", "rubric_version", "question_id", "points"))
    check(rubric["quiz_id"] == quiz["id"] and type(rubric["quiz_revision"]) is int
          and rubric["quiz_revision"] == quiz["revision"] and rubric["question_id"] == question["id"]
          and text(rubric["rubric_version"]) and rubric["rubric_version"] == quiz.get("rubric_version"),
          "细则与冻结题组、题号或评分版本不符")
    points = rubric["points"]
    check(isinstance(points, list) and points, "需提供冻结采分点")
    graph = {}
    total = Decimal(0)
    for point in points:
        fields(point, ("point_id", "description", "points"), ("depends_on", "critical"))
        key = point["point_id"]
        deps = point.get("depends_on", [])
        check(label(key) and key not in graph and text(point["description"])
              and type(point.get("critical", False)) is bool, "采分点无效或重复")
        check(isinstance(deps, list) and all(map(label, deps)) and len(deps) == len(set(deps)), "依赖无效")
        graph[key] = deps
        total += amount(point["points"])
    check(total == amount(question["points"]), "采分点总分与题目满分不符")
    check(all(dep in graph for deps in graph.values() for dep in deps), "未知采分点依赖")
    try:
        return list(TopologicalSorter(graph).static_order())
    except CycleError:
        raise ValueError("采分点依赖成环") from None


def evaluate(answer, points, order, findings):
    """Only the frozen weights determine scores. A reviewer must assess the full answer."""
    check(isinstance(findings, list) and len(findings) == len(order), "须逐点提交且不可增减采分点")
    index = normalized(answer)
    by_id = {p["point_id"]: p for p in points}
    rows = {}
    flags = set()
    for item in findings:
        fields(item, ("point_id", "hit", "reason", "semantic"), ("quote", "start", "context_reason"))
        key = item["point_id"]
        check(label(key) and key in by_id and key not in rows, "采分点重复或不存在")
        check(type(item["hit"]) is bool and text(item["reason"]), "缺少命中判断或依据")
        verdict = item["semantic"]
        check(verdict in ("supports", "equivalent", "absent", "contradicts", "unclear"), "语义结论无效")
        check("context_reason" not in item or text(item["context_reason"]), "上下文说明无效")
        quote = item.get("quote")
        span = None
        if item["hit"] or quote not in (None, ""):
            span = locate(index, quote, item.get("start"))
        else:
            check("start" not in item, "无引文不能设置位置")
        if verdict == "unclear":
            flags.add("uncertain")
        elif item["hit"] != (verdict in ("supports", "equivalent")):
            flags.add("semantic_conflict")
        if item["hit"] and CONTEXT.search(index[0]) and not item.get("context_reason"):
            flags.add("context_required")
        rows[key] = dict(item, span=span)
    score = Decimal(0)
    for key in order:
        point, row = by_id[key], rows[key]
        allowed = all(rows[d]["credited"] for d in point.get("depends_on", []))
        row["credited"] = allowed and row["hit"] and row["semantic"] in ("supports", "equivalent")
        row["awarded"] = point["points"] if row["credited"] else 0
        if row["credited"]:
            score += amount(point["points"])
    return {"points": [rows[k] for k in order], "score": float(score), "flags": sorted(flags)}
