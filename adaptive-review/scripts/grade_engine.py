"""Deterministic rubric grading engine for Adaptive Review (pure stdlib, zero eval)."""
import argparse
import json
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

EVAL_SOURCE = "deterministic"
GRADING_STATUS = "verified"

SUPPORTED_QUESTION_TYPES = (
    "single_choice",
    "multiple_choice",
    "true_false",
    "fill_blank",
    "numeric",
    "calculation",
)
CHOICE_TOKEN_RE = re.compile(r"^[A-Za-z0-9]+$")
NUMBER_PREFIX_RE = re.compile(
    r"^\s*([+-]?\d+\s*/\s*[+-]?\d+"
    r"|[+-]?\d+(?:\.\d+)?(?:\s*(?:[eE][+-]?\d+|[xX*×]\s*10\s*\^?\s*[+-]?\d+))?)"
    r"\s*(%?)"
    r"\s*(.*?)\s*$"
)
SCI_CROSS_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*[xX*×]\s*10\s*\^?\s*([+-]?\d+)$")
FRACTION_RE = re.compile(r"^([+-]?\d+)\s*/\s*([+-]?\d+)$")

TRUE_TOKENS = frozenset(("true", "t", "1", "对", "正确", "是", "√", "✓"))
FALSE_TOKENS = frozenset(("false", "f", "0", "错", "错误", "否", "×", "✗"))

# Exact Decimal SI conversion tables: unit -> (dimension, scale_to_base, offset_to_base)
UNIT_TABLE = {
    # mass (base: kg)
    "mg": ("mass", Decimal("0.000001"), Decimal(0)),
    "g": ("mass", Decimal("0.001"), Decimal(0)),
    "kg": ("mass", Decimal("1"), Decimal(0)),
    "t": ("mass", Decimal("1000"), Decimal(0)),
    # length (base: m)
    "mm": ("length", Decimal("0.001"), Decimal(0)),
    "cm": ("length", Decimal("0.01"), Decimal(0)),
    "dm": ("length", Decimal("0.1"), Decimal(0)),
    "m": ("length", Decimal("1"), Decimal(0)),
    "km": ("length", Decimal("1000"), Decimal(0)),
    # time (base: s)
    "ms": ("time", Decimal("0.001"), Decimal(0)),
    "s": ("time", Decimal("1"), Decimal(0)),
    "min": ("time", Decimal("60"), Decimal(0)),
    "h": ("time", Decimal("3600"), Decimal(0)),
    # area (base: m2)
    "mm2": ("area", Decimal("0.000001"), Decimal(0)),
    "cm2": ("area", Decimal("0.0001"), Decimal(0)),
    "m2": ("area", Decimal("1"), Decimal(0)),
    "km2": ("area", Decimal("1000000"), Decimal(0)),
    # volume (base: m3)
    "ml": ("volume", Decimal("0.000001"), Decimal(0)),
    "cm3": ("volume", Decimal("0.000001"), Decimal(0)),
    "l": ("volume", Decimal("0.001"), Decimal(0)),
    "dm3": ("volume", Decimal("0.001"), Decimal(0)),
    "m3": ("volume", Decimal("1"), Decimal(0)),
    # speed (base: m/s; exact km/h handled via rational numerator/denominator)
    "m/s": ("speed", Decimal("1"), Decimal(0)),
    "km/h": ("speed", (Decimal("1000"), Decimal("3600")), Decimal(0)),
    # energy (base: J)
    "j": ("energy", Decimal("1"), Decimal(0)),
    "kj": ("energy", Decimal("1000"), Decimal(0)),
    "mj": ("energy", Decimal("1000000"), Decimal(0)),
    "wh": ("energy", Decimal("3600"), Decimal(0)),
    "kwh": ("energy", Decimal("3600000"), Decimal(0)),
    # power (base: W)
    "w": ("power", Decimal("1"), Decimal(0)),
    "kw": ("power", Decimal("1000"), Decimal(0)),
    "mw": ("power", Decimal("1000000"), Decimal(0)),
    # pressure (base: Pa)
    "pa": ("pressure", Decimal("1"), Decimal(0)),
    "kpa": ("pressure", Decimal("1000"), Decimal(0)),
    "mpa": ("pressure", Decimal("1000000"), Decimal(0)),
    # frequency (base: Hz)
    "hz": ("frequency", Decimal("1"), Decimal(0)),
    "khz": ("frequency", Decimal("1000"), Decimal(0)),
    "mhz": ("frequency", Decimal("1000000"), Decimal(0)),
    "ghz": ("frequency", Decimal("1000000000"), Decimal(0)),
    # current (base: A)
    "ma": ("current", Decimal("0.001"), Decimal(0)),
    "a": ("current", Decimal("1"), Decimal(0)),
    # voltage (base: V)
    "mv": ("voltage", Decimal("0.001"), Decimal(0)),
    "v": ("voltage", Decimal("1"), Decimal(0)),
    "kv": ("voltage", Decimal("1000"), Decimal(0)),
    # resistance (base: ohm)
    "ohm": ("resistance", Decimal("1"), Decimal(0)),
    "kohm": ("resistance", Decimal("1000"), Decimal(0)),
    "mohm": ("resistance", Decimal("1000000"), Decimal(0)),
    # temperature (base: K)
    "k": ("temperature", Decimal("1"), Decimal(0)),
    "c": ("temperature", Decimal("1"), Decimal("273.15")),
}

# Case-sensitive unit aliases mapped to canonical lowercase table keys (distinguishes m/M, mA/MA, etc.)
UNIT_CASE_MAP = {
    "mg": "mg", "g": "g", "kg": "kg", "t": "t",
    "mm": "mm", "cm": "cm", "dm": "dm", "m": "m", "km": "km",
    "ms": "ms", "s": "s", "min": "min", "h": "h",
    "mm2": "mm2", "mm²": "mm2", "cm2": "cm2", "cm²": "cm2",
    "m2": "m2", "m²": "m2", "km2": "km2", "km²": "km2",
    "ml": "ml", "mL": "ml", "cm3": "cm3", "cm³": "cm3",
    "l": "l", "L": "l", "dm3": "dm3", "dm³": "dm3",
    "m3": "m3", "m³": "m3",
    "m/s": "m/s", "km/h": "km/h",
    "J": "j", "kJ": "kj", "MJ": "mj", "Wh": "wh", "kWh": "kwh",
    "W": "w", "kW": "kw", "MW": "mw",
    "Pa": "pa", "kPa": "kpa", "MPa": "mpa",
    "Hz": "hz", "kHz": "khz", "MHz": "mhz", "GHz": "ghz",
    "mA": "ma", "A": "a",
    "mV": "mv", "V": "v", "kV": "kv",
    "ohm": "ohm", "Ω": "ohm", "kohm": "kohm", "kΩ": "kohm", "Mohm": "mohm", "MΩ": "mohm",
    "K": "k", "C": "c", "°C": "c", "℃": "c",
}

ROUNDING_MODES = {
    "ROUND_HALF_UP": ROUND_HALF_UP,
    "ROUND_HALF_EVEN": ROUND_HALF_EVEN,
}

# Fullwidth ASCII -> halfwidth ASCII mapping (preserves sign, dot, slash, %, letters, digits)
_FULLWIDTH_TRANS = str.maketrans(
    {chr(0xFF01 + i): chr(0x21 + i) for i in range(94)} | {"\u3000": " ", "－": "-", "−": "-", "／": "/"}
)


class GradingContractError(ValueError):
    """Raised when a rubric contract is invalid, malformed, or cyclic."""


def _is_num(val):
    return isinstance(val, (int, float, Decimal)) and not isinstance(val, bool)


MAX_EXPONENT = 1000
MAX_DIGITS = 1000


def _in_range(value):
    return (value.is_finite() and len(value.as_tuple().digits) <= MAX_DIGITS
            and abs(value.as_tuple().exponent) <= MAX_EXPONENT
            and abs(value.adjusted()) <= MAX_EXPONENT)


def _to_decimal(val, label):
    # Rule values are private, including malformed ones. Never echo raw input.
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal, str)):
        raise GradingContractError(f"Invalid numeric value in {label}")
    try:
        dec = Decimal(str(val).strip())
    except (ValueError, InvalidOperation):
        raise GradingContractError(f"Invalid numeric value in {label}") from None
    if not _in_range(dec):
        raise GradingContractError(f"Numeric value outside supported range in {label}")
    return dec


def _format_score(dec):
    if dec == dec.to_integral_value():
        return int(dec)
    return float(dec)


def _normalize_text(text, *, case_sensitive=False, normalize_whitespace=True, normalize_fullwidth=True):
    s = text
    if normalize_fullwidth:
        s = s.translate(_FULLWIDTH_TRANS)
    if normalize_whitespace:
        s = " ".join(s.split())
        s = re.sub(r"\s*=\s*", "=", s)
    else:
        s = s.strip()
    if not case_sensitive:
        s = s.lower()
    return s


def _normalize_unit(raw_unit):
    if not raw_unit:
        return None
    u = raw_unit.translate(_FULLWIDTH_TRANS).strip()
    u = re.sub(r"\s+", "", u)
    if u in UNIT_CASE_MAP:
        return UNIT_CASE_MAP[u]
    return None


def _unit_transform(unit):
    dim, scale, offset = UNIT_TABLE[unit]
    factor = Fraction(scale[0]) / Fraction(scale[1]) if isinstance(scale, tuple) else Fraction(scale)
    return dim, factor, Fraction(offset)


def _parse_numeric_and_unit(raw_text, *, allow_percent=False):
    """Parse a deterministic numeric literal (and optional unit) into Decimal."""
    if not isinstance(raw_text, str):
        return None, None, "non_string_answer"
    cleaned = raw_text.translate(_FULLWIDTH_TRANS).strip()
    if not cleaned:
        return None, None, "empty_answer"
    if len(cleaned) > MAX_DIGITS + 64:
        return None, None, "numeric_out_of_range"
    # Reject comma-grouped or formula-like multi-operator expressions safely
    m = NUMBER_PREFIX_RE.match(cleaned)
    if not m:
        return None, None, "unparseable_numeric"
    num_str, pct, unit_raw = m.group(1).strip(), m.group(2), m.group(3).strip()
    # Reject ambiguous leftover operators/variables embedded in numeric strings
    if unit_raw and re.search(r"[=+*()^,;]|(?:\d)", unit_raw):
        # Allow superscript digits ² ³ in units like m²/cm³ and digit-2/3 in m2/cm3
        if not re.fullmatch(r"[A-Za-z°℃Ωµμ²³23/]+", unit_raw):
            return None, None, "ambiguous_expression"

    # Bound exponents before arithmetic, including e/E and fraction notation.
    fm = FRACTION_RE.match(num_str)
    sm = SCI_CROSS_RE.match(num_str)
    try:
        if fm:
            numer, denom = Decimal(fm.group(1)), Decimal(fm.group(2))
            if denom == 0:
                return None, None, "division_by_zero"
            if not _in_range(numer) or not _in_range(denom):
                return None, None, "numeric_out_of_range"
            val = Fraction(numer) / Fraction(denom)
        else:
            if sm:
                exp = int(sm.group(2))
                if abs(exp) > MAX_EXPONENT:
                    return None, None, "exponent_out_of_range"
                literal = sm.group(1) + "e" + str(exp)
            else:
                literal = re.sub(r"\s+", "", num_str)
            dec = Decimal(literal)
            if not _in_range(dec):
                return None, None, "numeric_out_of_range"
            val = Fraction(dec)
    except (InvalidOperation, ValueError, OverflowError):
        return None, None, "unparseable_numeric"
    if pct:
        if not allow_percent or unit_raw:
            return None, None, "unsupported_percent"
        val /= 100
    return val, unit_raw, None


def _round_value(value, decimals, mode):
    # Round exactly once, even at a half-way boundary after a rational conversion.
    factor = 10 ** decimals
    scaled = value * factor
    if abs(scaled) >= 10 ** 34:
        raise OverflowError
    whole, remainder = divmod(abs(scaled.numerator), scaled.denominator)
    twice = 2 * remainder
    if twice > scaled.denominator or (
        twice == scaled.denominator and (mode == "ROUND_HALF_UP" or whole % 2)
    ):
        whole += 1
    return Fraction(-whole if value < 0 else whole, factor)


def _validate_criteria(qid, q_pts, criteria):
    if not isinstance(criteria, list) or not criteria:
        raise GradingContractError(f"Question {qid} criteria must be a non-empty list")
    by_id = {}
    graph = {}
    total_pts = Decimal(0)
    for c in criteria:
        if not isinstance(c, dict):
            raise GradingContractError(f"Question {qid} criterion must be an object")
        cid = c.get("id")
        if not isinstance(cid, str) or not cid.strip() or cid in by_id:
            raise GradingContractError(f"Question {qid} has duplicate or invalid criterion id: {cid!r}")
        cpts = _to_decimal(c.get("points"), f"{qid}.{cid}.points")
        if cpts < 0:
            raise GradingContractError(f"Question {qid}.{cid} points must be >= 0")
        deps = c.get("depends_on") or []
        if not isinstance(deps, list) or not all(isinstance(d, str) and d.strip() for d in deps):
            raise GradingContractError(f"Question {qid}.{cid} depends_on must be list of strings")
        by_id[cid] = c
        graph[cid] = deps
        total_pts += cpts
    for cid, deps in graph.items():
        for dep in deps:
            if dep not in by_id:
                raise GradingContractError(f"Question {qid}.{cid} depends on unknown criterion: {dep}")
    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise GradingContractError(f"Question {qid} criteria dependency cycle detected") from exc
    if total_pts > q_pts:
        raise GradingContractError(f"Question {qid} criteria points exceed question points")
    return order, by_id


def validate_rubric(rubric):
    """Validate a frozen rubric specification; raise GradingContractError if malformed."""
    if not isinstance(rubric, dict):
        raise GradingContractError("Rubric must be an object")
    for req in ("rubric_version", "quiz_id"):
        val = rubric.get(req)
        if not isinstance(val, str) or not val.strip():
            raise GradingContractError(f"Rubric missing valid {req}")
    rev = rubric.get("quiz_revision")
    if type(rev) is not int or rev < 1:
        raise GradingContractError("Rubric quiz_revision must be a positive integer")
    questions = rubric.get("questions")
    if not isinstance(questions, list) or not questions:
        raise GradingContractError("Rubric questions must be a non-empty list")

    seen_qids = set()
    for q in questions:
        if not isinstance(q, dict):
            raise GradingContractError("Rubric question entry must be an object")
        qid = q.get("id")
        if not isinstance(qid, str) or not qid.strip() or qid in seen_qids:
            raise GradingContractError(f"Invalid or duplicate question id: {qid!r}")
        seen_qids.add(qid)
        qtype = q.get("type")
        if qtype not in SUPPORTED_QUESTION_TYPES:
            raise GradingContractError(f"Unsupported question type for {qid}: {qtype!r}")
        pts = _to_decimal(q.get("points"), f"{qid}.points")
        if pts < 0:
            raise GradingContractError(f"Question {qid} points must be >= 0")
        has_rule = isinstance(q.get("rule"), dict)
        has_criteria = "criteria" in q and q["criteria"] is not None
        if not has_rule and not has_criteria:
            raise GradingContractError(f"Question {qid} requires either rule or criteria")
        if has_criteria:
            _validate_criteria(qid, pts, q["criteria"])
            for criterion in q["criteria"]:
                if criterion.get("type", qtype) in ("numeric", "calculation"):
                    for name in ("rule", "carry_forward_rule"):
                        rule = criterion.get(name)
                        if isinstance(rule, dict) and rule.get("rule_type") != "manual_or_semantic":
                            _numeric_parameters(qid, rule, _to_decimal(criterion["points"], "criterion.points"))
        elif qtype in ("numeric", "calculation") and q["rule"].get("rule_type") != "manual_or_semantic":
            _numeric_parameters(qid, q["rule"], pts)
    return rubric


def _parse_choice_tokens(raw_answer, *, multi):
    if isinstance(raw_answer, list):
        tokens = raw_answer
    elif isinstance(raw_answer, str):
        s = raw_answer.translate(_FULLWIDTH_TRANS).strip()
        if not s:
            return [], None
        if s.startswith("["):
            try:
                parsed = json.loads(s)
            except json.JSONDecodeError:
                return None, "invalid_choice_json"
            if not isinstance(parsed, list):
                return None, "invalid_choice_format"
            tokens = parsed
        elif "," in s or " " in s or "、" in s:
            tokens = [t.strip() for t in re.split(r"[,、\s]+", s) if t.strip()]
        elif multi and len(s) > 1 and s.isalpha() and s.isascii():
            tokens = list(s)
        else:
            tokens = [s]
    else:
        return None, "invalid_choice_format"
    if not all(isinstance(t, str) and CHOICE_TOKEN_RE.match(t.strip()) for t in tokens):
        return None, "invalid_choice_token"
    norm = [t.strip().upper() for t in tokens]
    if len(norm) != len(set(norm)):
        return None, "duplicate_choice_option"
    if not multi and len(norm) > 1:
        return None, "multiple_options_for_single_choice"
    return norm, None


def _unresolved_result(qid, max_pts, reason):
    return {
        "question_id": qid,
        "outcome": "unresolved",
        "score": None,
        "max_score": _format_score(max_pts),
        "eval_source": None,
        "grading_status": None,
        "error_types": [],
        "unresolved_reason": reason,
        "public_feedback": f"暂无法由程序确定性判定（{reason}），已转交人工/复核处理。",
        "criterion_results": [],
    }


def _graded_result(qid, score_dec, max_pts, error_types, public_feedback, criterion_results=None):
    clamped = max(Decimal(0), min(max_pts, score_dec))
    return {
        "question_id": qid,
        "outcome": "graded",
        "score": _format_score(clamped),
        "max_score": _format_score(max_pts),
        "eval_source": EVAL_SOURCE,
        "grading_status": GRADING_STATUS,
        "error_types": error_types,
        "unresolved_reason": None,
        "public_feedback": public_feedback,
        "criterion_results": criterion_results or [],
    }


def _numeric_parameters(qid, rule, max_pts):
    for field in ("allow_percent", "require_unit", "round_before_compare"):
        if field in rule and type(rule[field]) is not bool:
            raise GradingContractError(f"Invalid {field} for {qid}")
    if "expected" not in rule:
        raise GradingContractError(f"Numeric rule for {qid} missing expected value")
    expected = _to_decimal(rule["expected"], f"{qid}.rule.expected")
    expected_unit_raw = rule.get("unit")
    expected_unit = None
    if expected_unit_raw is not None and str(expected_unit_raw).strip() != "":
        expected_unit = _normalize_unit(str(expected_unit_raw))
    abs_tol = _to_decimal(rule["abs_tol"], f"{qid}.rule.abs_tol") if rule.get("abs_tol") is not None else None
    rel_tol = _to_decimal(rule["rel_tol"], f"{qid}.rule.rel_tol") if rule.get("rel_tol") is not None else None
    if abs_tol is not None and abs_tol < 0:
        raise GradingContractError(f"Negative abs_tol for {qid}")
    if rel_tol is not None and rel_tol < 0:
        raise GradingContractError(f"Negative rel_tol for {qid}")
    rounding_decimals = rule.get("rounding_decimals")
    if rounding_decimals is not None and (type(rounding_decimals) is not int or not 0 <= rounding_decimals <= 34):
        raise GradingContractError(f"Invalid rounding_decimals for {qid}")
    rounding_mode = rule.get("rounding_mode", "ROUND_HALF_UP")
    if not isinstance(rounding_mode, str) or rounding_mode not in ROUNDING_MODES:
        raise GradingContractError(f"Invalid rounding_mode for {qid}")
    if rule.get("missing_unit_score") is not None and rule.get("unit_penalty") is not None:
        raise GradingContractError(f"Conflicting unit scoring rules for {qid}")
    missing_unit_score = None
    if rule.get("missing_unit_score") is not None:
        missing_unit_score = _to_decimal(rule["missing_unit_score"], f"{qid}.rule.missing_unit_score")
    elif rule.get("unit_penalty") is not None:
        missing_unit_score = max_pts - _to_decimal(rule["unit_penalty"], f"{qid}.rule.unit_penalty")
    if missing_unit_score is not None and not 0 <= missing_unit_score <= max_pts:
        raise GradingContractError(f"Invalid unit penalty or missing-unit score for {qid}")

    return expected, expected_unit, abs_tol, rel_tol, missing_unit_score


def _grade_numeric_rule(qid, rule, raw_answer, max_pts, *, reveal_answer=False):
    expected, expected_unit, abs_tol, rel_tol, missing_unit_score = _numeric_parameters(qid, rule, max_pts)
    expected_unit_raw = rule.get("unit")
    allow_percent = rule.get("allow_percent", expected_unit is None)
    require_unit = rule.get("require_unit", expected_unit is not None)
    if expected_unit is None and expected_unit_raw is not None and str(expected_unit_raw).strip():
        return _unresolved_result(qid, max_pts, "unsupported_unit")
    actual_val, actual_unit_raw, parse_err = _parse_numeric_and_unit(raw_answer, allow_percent=allow_percent)
    if parse_err is not None:
        if parse_err == "empty_answer":
            return _graded_result(qid, Decimal(0), max_pts, ["knowledge_gap"], "未作答。")
        return _unresolved_result(qid, max_pts, parse_err)

    # Convert the answer into the rule's unit. Offsets apply to values, never to tolerances.
    unit_missing = expected_unit is not None and not actual_unit_raw and require_unit
    if actual_unit_raw:
        actual_unit = _normalize_unit(actual_unit_raw)
        if actual_unit is None:
            return _unresolved_result(qid, max_pts, "unsupported_unit")
        if expected_unit is None or UNIT_TABLE[actual_unit][0] != UNIT_TABLE[expected_unit][0]:
            return _graded_result(qid, Decimal(0), max_pts, ["unit_dimension_error"], "单位量纲不符。")
        _, scale, offset = _unit_transform(actual_unit)
        _, target_scale, target_offset = _unit_transform(expected_unit)
        actual_val = (actual_val * scale + offset - target_offset) / target_scale

    exp_cmp, act_cmp = Fraction(expected), actual_val
    rounding_decimals = rule.get("rounding_decimals")
    if rounding_decimals is not None and rule.get("round_before_compare", False):
        rounding_mode = rule.get("rounding_mode", "ROUND_HALF_UP")
        try:
            exp_cmp = _round_value(exp_cmp, rounding_decimals, rounding_mode)
        except OverflowError:
            raise GradingContractError(f"Expected value cannot be rounded for {qid}") from None
        try:
            act_cmp = _round_value(act_cmp, rounding_decimals, rounding_mode)
        except OverflowError:
            return _unresolved_result(qid, max_pts, "rounding_out_of_range")

    diff = abs(act_cmp - exp_cmp)
    matched = (diff == 0 or (abs_tol is not None and diff <= Fraction(abs_tol))
               or (rel_tol is not None and diff <= abs(exp_cmp) * Fraction(rel_tol)))

    if not matched:
        errs = ["arithmetic_or_substitution"]
        if unit_missing:
            errs.append("unit_dimension_error")
        fb = (
            f"数值不符（参考答案：{expected}{(' ' + expected_unit_raw) if expected_unit_raw else ''}）。"
            if reveal_answer
            else "数值超出允许误差范围。"
        )
        return _graded_result(qid, Decimal(0), max_pts, errs, fb)

    if unit_missing:
        score = missing_unit_score if missing_unit_score is not None else Decimal(0)
        return _graded_result(qid, score, max_pts, ["unit_dimension_error"], "数值正确，但缺少单位。")

    return _graded_result(qid, max_pts, max_pts, [], "回答正确。")


def _grade_rule_item(qid, qtype, rule, raw_answer, max_pts, *, reveal_answer=False):
    if rule.get("rule_type") == "manual_or_semantic":
        return _unresolved_result(qid, max_pts, "manual_or_semantic")

    if qtype == "single_choice":
        allowed = rule.get("options")
        key = rule.get("key")
        if not isinstance(key, list) or len(key) != 1 or not isinstance(key[0], str):
            raise GradingContractError(f"single_choice rule for {qid} requires 1-item key list")
        expected = key[0].strip().upper()
        if allowed is not None and expected not in {x.upper() for x in allowed}:
            raise GradingContractError(f"single_choice key not in options for {qid}")
        tokens, err = _parse_choice_tokens(raw_answer, multi=False)
        if err:
            return _unresolved_result(qid, max_pts, err)
        if not tokens:
            return _graded_result(qid, Decimal(0), max_pts, ["knowledge_gap"], "未作答。")
        if allowed is not None and tokens[0] not in {x.upper() for x in allowed}:
            return _unresolved_result(qid, max_pts, "unknown_option")
        if tokens[0] == expected:
            return _graded_result(qid, max_pts, max_pts, [], "回答正确。")
        fb = f"选择有误（正确选项：{expected}）。" if reveal_answer else "选择有误。"
        return _graded_result(qid, Decimal(0), max_pts, ["concept_confusion"], fb)

    if qtype == "multiple_choice":
        allowed = rule.get("options")
        key = rule.get("key")
        if not isinstance(key, list) or not key or not all(isinstance(x, str) for x in key):
            raise GradingContractError(f"multiple_choice rule for {qid} requires non-empty key list")
        expected_set = {x.strip().upper() for x in key}
        if allowed is not None and not expected_set <= {x.upper() for x in allowed}:
            raise GradingContractError(f"multiple_choice key not in options for {qid}")
        policy = rule.get("scoring_policy", "all_or_nothing")
        if policy not in ("all_or_nothing", "partial_no_wrong"):
            raise GradingContractError(f"Unsupported multiple_choice scoring_policy for {qid}")
        tokens, err = _parse_choice_tokens(raw_answer, multi=True)
        if err:
            return _unresolved_result(qid, max_pts, err)
        if not tokens:
            return _graded_result(qid, Decimal(0), max_pts, ["knowledge_gap"], "未作答。")
        chosen = set(tokens)
        if allowed is not None and not chosen <= {x.upper() for x in allowed}:
            return _unresolved_result(qid, max_pts, "unknown_option")
        if chosen == expected_set:
            return _graded_result(qid, max_pts, max_pts, [], "回答正确。")
        if policy == "partial_no_wrong" and chosen < expected_set:
            if rule.get("partial_points") is not None:
                p_pts = _to_decimal(rule["partial_points"], f"{qid}.rule.partial_points")
            else:
                with localcontext() as ctx:
                    ctx.prec = 34
                    p_pts = (max_pts * Decimal(len(chosen)) / Decimal(len(expected_set))).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
            fb = f"选项不完整（正确选项：{','.join(sorted(expected_set))}）。" if reveal_answer else "选项不完整，部分得分。"
            return _graded_result(qid, p_pts, max_pts, ["incomplete_recall"], fb)
        fb = f"选项有误（正确选项：{','.join(sorted(expected_set))}）。" if reveal_answer else "选项有误。"
        return _graded_result(qid, Decimal(0), max_pts, ["concept_confusion"], fb)

    if qtype == "true_false":
        expected = rule.get("key")
        if not isinstance(expected, bool):
            raise GradingContractError(f"true_false rule for {qid} requires boolean key")
        if not isinstance(raw_answer, (str, bool)):
            return _unresolved_result(qid, max_pts, "invalid_true_false_answer")
        if isinstance(raw_answer, bool):
            chosen = raw_answer
        else:
            norm = _normalize_text(raw_answer)
            if not norm:
                return _graded_result(qid, Decimal(0), max_pts, ["knowledge_gap"], "未作答。")
            if norm in TRUE_TOKENS:
                chosen = True
            elif norm in FALSE_TOKENS:
                chosen = False
            else:
                return _unresolved_result(qid, max_pts, "unparseable_true_false")
        if chosen == expected:
            return _graded_result(qid, max_pts, max_pts, [], "判断正确。")
        fb = f"判断有误（正确：{expected}）。" if reveal_answer else "判断有误。"
        return _graded_result(qid, Decimal(0), max_pts, ["concept_confusion"], fb)

    if qtype == "fill_blank":
        accepted = rule.get("accepted")
        if not isinstance(accepted, list) or not accepted or not all(isinstance(x, str) for x in accepted):
            raise GradingContractError(f"fill_blank rule for {qid} requires non-empty accepted list")
        if not isinstance(raw_answer, str):
            return _unresolved_result(qid, max_pts, "non_string_answer")
        if not raw_answer.strip():
            return _graded_result(qid, Decimal(0), max_pts, ["knowledge_gap"], "未作答。")
        opts = {
            "case_sensitive": bool(rule.get("case_sensitive", False)),
            "normalize_whitespace": bool(rule.get("normalize_whitespace", True)),
            "normalize_fullwidth": bool(rule.get("normalize_fullwidth", True)),
        }
        actual_norm = _normalize_text(raw_answer, **opts)
        accepted_norm = {_normalize_text(x, **opts) for x in accepted}
        if actual_norm in accepted_norm:
            return _graded_result(qid, max_pts, max_pts, [], "回答正确。")
        fb = f"答案不匹配（参考：{accepted[0]}）。" if reveal_answer else "答案与预期表达不符。"
        return _graded_result(qid, Decimal(0), max_pts, ["nonstandard_expression"], fb)

    if qtype in ("numeric", "calculation"):
        return _grade_numeric_rule(qid, rule, raw_answer, max_pts, reveal_answer=reveal_answer)

    raise GradingContractError(f"Unsupported question type: {qtype!r}")


def grade_question(q_rubric, raw_answer, *, reveal_answer=False):
    """Deterministically grade a single question response without side effects."""
    if not isinstance(q_rubric, dict):
        raise GradingContractError("Question rubric must be an object")
    qid = q_rubric.get("id")
    qtype = q_rubric.get("type")
    if not isinstance(qid, str) or not qid.strip():
        raise GradingContractError("Question rubric missing id")
    if qtype not in SUPPORTED_QUESTION_TYPES:
        raise GradingContractError(f"Unsupported question type for {qid}: {qtype!r}")
    max_pts = _to_decimal(q_rubric.get("points"), f"{qid}.points")
    if max_pts < 0:
        raise GradingContractError(f"Question {qid} points must be >= 0")

    criteria = q_rubric.get("criteria")
    if criteria is not None:
        order, by_id = _validate_criteria(qid, max_pts, criteria)
        if not isinstance(raw_answer, dict):
            return _unresolved_result(qid, max_pts, "missing_structured_criteria_answer")
        crit_results = []
        crit_passed = {}
        total_score = Decimal(0)
        error_types = []
        for cid in order:
            c = by_id[cid]
            cpts = _to_decimal(c["points"], f"{qid}.{cid}.points")
            deps = c.get("depends_on") or []
            dep_failed = any(not crit_passed.get(d, False) for d in deps)
            if dep_failed and not c.get("carry_forward_error", False):
                crit_passed[cid] = False
                crit_results.append({"id": cid, "score": 0, "max_score": _format_score(cpts), "outcome": "skipped_dependency"})
                continue
            ctype = c.get("type", qtype)
            crule = c.get("rule")
            if not isinstance(crule, dict):
                return _unresolved_result(qid, max_pts, f"missing_rule:{cid}")
            c_raw = raw_answer.get(cid, "")
            # Carry-forward alternative expectation (pure config, zero eval)
            if dep_failed and c.get("carry_forward_error", False) and isinstance(c.get("carry_forward_rule"), dict):
                crule = c["carry_forward_rule"]
            res = _grade_rule_item(f"{qid}.{cid}", ctype, crule, c_raw, cpts, reveal_answer=reveal_answer)
            if res["outcome"] == "unresolved":
                return _unresolved_result(qid, max_pts, f"criterion_unresolved:{cid}:{res['unresolved_reason']}")
            c_score = _to_decimal(res["score"], f"{qid}.{cid}.score")
            crit_passed[cid] = c_score == cpts
            total_score += c_score
            for e in res["error_types"]:
                if e not in error_types:
                    error_types.append(e)
            crit_results.append({
                "id": cid,
                "score": res["score"],
                "max_score": res["max_score"],
                "outcome": "graded",
                "carry_forward_applied": bool(dep_failed and c.get("carry_forward_error", False)),
            })
        fb = "全部采分点达成。" if total_score == max_pts else "部分采分点未达成。"
        return _graded_result(qid, total_score, max_pts, error_types, fb, crit_results)

    rule = q_rubric.get("rule")
    if not isinstance(rule, dict):
        raise GradingContractError(f"Question {qid} missing rule")
    return _grade_rule_item(qid, qtype, rule, raw_answer, max_pts, reveal_answer=reveal_answer)


def grade_quiz(rubric, submissions, *, reveal_answer=False):
    """Grade all questions in a validated rubric and aggregate totals safely."""
    validate_rubric(rubric)
    if not isinstance(submissions, dict):
        raise GradingContractError("Submissions must be a dict keyed by question_id")

    confirmed_score = Decimal(0)
    confirmed_max_score = Decimal(0)
    pending_points = Decimal(0)
    total_max_score = Decimal(0)
    unresolved_ids = []
    results = []

    for q in rubric["questions"]:
        qid = q["id"]
        q_pts = _to_decimal(q["points"], f"{qid}.points")
        total_max_score += q_pts
        res = grade_question(q, submissions.get(qid, ""), reveal_answer=reveal_answer)
        for key in ("quiz_id", "quiz_revision", "rubric_version"):
            res[key] = rubric[key]
        results.append(res)
        if res["outcome"] == "graded":
            confirmed_score += _to_decimal(res["score"], f"{qid}.score")
            confirmed_max_score += q_pts
        else:
            pending_points += q_pts
            unresolved_ids.append(qid)

    final_total = None if unresolved_ids else _format_score(confirmed_score)
    coverage = round((len(rubric["questions"]) - len(unresolved_ids)) / len(rubric["questions"]), 6)
    return {
        "rubric_version": rubric["rubric_version"],
        "quiz_id": rubric["quiz_id"],
        "quiz_revision": rubric["quiz_revision"],
        "confirmed_score": _format_score(confirmed_score),
        "confirmed_max_score": _format_score(confirmed_max_score),
        "pending_review_points": _format_score(pending_points),
        "total_max_score": _format_score(total_max_score),
        "final_total_score": final_total,
        "unresolved_question_ids": unresolved_ids,
        "coverage_rate": coverage,
        "results": results,
    }


def build_grading_revision(
    attempt,
    grade_result,
    *,
    revision_id,
    supersedes,
    rubric_version,
    recorded_at,
    reason="确定性程序评分",
    quiz=None,
):
    """Build a Schema 1.3 grading_revisions entry from a graded deterministic result."""
    if not isinstance(attempt, dict) or not attempt.get("id") or attempt.get("status") not in ("submitted", "retested"):
        raise GradingContractError("Valid attempt dict with id is required")
    if not isinstance(grade_result, dict) or grade_result.get("outcome") != "graded":
        raise GradingContractError("Cannot build grading revision from unresolved grade result")
    if (not attempt.get("question_id") or grade_result.get("question_id") != attempt["question_id"]
            or grade_result.get("eval_source") != EVAL_SOURCE
            or grade_result.get("grading_status") != GRADING_STATUS):
        raise GradingContractError("Result does not match the attempt or verified scoring source")
    score, maximum = grade_result.get("score"), grade_result.get("max_score")
    if not _is_num(score) or not _is_num(maximum):
        raise GradingContractError("Invalid result score")
    if not 0 <= _to_decimal(score, "score") <= _to_decimal(maximum, "max_score"):
        raise GradingContractError("Invalid result score")
    if not _is_num(attempt.get("max_score")) or maximum != attempt["max_score"]:
        raise GradingContractError("Attempt and result maxima differ")
    if not isinstance(rubric_version, str) or not rubric_version.strip():
        raise GradingContractError("A frozen rubric version is required")
    if grade_result.get("rubric_version", rubric_version) != rubric_version:
        raise GradingContractError("Result rubric version differs")
    if quiz is not None or "quiz_id" in grade_result or "quiz_revision" in grade_result:
        if (not isinstance(quiz, dict) or not quiz.get("id")
                or grade_result.get("quiz_id") != quiz["id"]
                or type(grade_result.get("quiz_revision")) is not int
                or grade_result["quiz_revision"] != quiz.get("revision")
                or rubric_version != quiz.get("rubric_version")
                or not any(q["id"] == attempt["question_id"] and q["points"] == maximum
                           for q in quiz.get("questions", []))):
            raise GradingContractError("Result does not match the frozen quiz")
    if not isinstance(revision_id, str) or not revision_id.strip():
        raise GradingContractError("revision_id must be a non-empty string")
    if supersedes is not None and (not isinstance(supersedes, str) or not supersedes.strip()):
        raise GradingContractError("supersedes must be None or a non-empty string")
    if not isinstance(recorded_at, str) or not recorded_at.strip():
        raise GradingContractError("recorded_at ISO-8601 timestamp is required")
    return {
        "revision_id": revision_id,
        "attempt_id": attempt["id"],
        "supersedes": supersedes,
        "rubric_version": rubric_version,
        "grading_basis": attempt.get("grading_basis") or "official_rubric",
        "eval_source": EVAL_SOURCE,
        "grading_status": GRADING_STATUS,
        "score": grade_result["score"],
        "max_score": grade_result["max_score"],
        "reason": reason,
        "recorded_at": recorded_at,
    }


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Deterministic rubric grader for Adaptive Review")
    parser.add_argument("rubric")
    parser.add_argument("submissions")
    parser.add_argument("--out")
    parser.add_argument("--reveal-answer", action="store_true")
    args = parser.parse_args(argv)
    try:
        rubric = json.loads(Path(args.rubric).read_text(encoding="utf-8-sig"))
        submissions = json.loads(Path(args.submissions).read_text(encoding="utf-8-sig"))
        result = grade_quiz(rubric, submissions, reveal_answer=args.reveal_answer)
        rendered = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if args.out:
            out_p = Path(args.out)
            if out_p.exists():
                raise OSError(f"拒绝覆盖已有文件: {out_p}")
            with out_p.open("x", encoding="utf-8", newline="\n") as fh:
                fh.write(rendered)
            print("OK")
        else:
            print(rendered, end="")
        return 0
    except GradingContractError:
        print("未完成: 评分规则无效，请核对题号、分值与规则字段。", file=sys.stderr)
        return 1
    except (ValueError, OSError, TypeError, ArithmeticError, AttributeError):
        print("未完成: 请检查文件、输入格式及评分规则。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
