"""Render a validated quiz/practice JSON payload into a standalone offline HTML file."""
import argparse
import json
import sys
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SCHEMA = json.loads((ASSETS / "ui-schema.json").read_text(encoding="utf-8"))
TEMPLATE_PATH = ASSETS / "ui" / "template.html"
V = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
FORBIDDEN_FORMAL_KEYS = frozenset((
    "key",
    "why",
    "back",
    "reference_answer",
    "answer_key",
    "rubric",
    "private_rubric",
    "rubric_items",
    "solution",
    "reference_solution",
    "scoring_rules",
))
FORBIDDEN_FORMAL_TOP_KEYS = frozenset(("rubric", "private_rubric", "answer_key", "reference_answers"))


def check(ok, message):
    if not ok:
        raise ValueError(message)


def pairs(items):
    check(len(dict(items)) == len(items), "重复 JSON 键")
    return dict(items)


def escape_inline_json(data):
    """Safely serialize DATA for embedding inside an HTML <script> block."""
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False)
    return (
        raw.replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
        .replace("\u2028", r"\u2028")
        .replace("\u2029", r"\u2029")
    )


def validate_ui_data(data):
    check(isinstance(data, dict), "输入须为 JSON 对象")
    kind = data.get("kind")
    if kind in ("quiz-group", "answer-sheet"):
        top_leaked = FORBIDDEN_FORMAL_TOP_KEYS & set(data.keys())
        check(not top_leaked, f"正式卷顶层禁止包含私有评分字段: {sorted(top_leaked)}")
    if kind in ("quiz-group", "answer-sheet") and isinstance(data.get("items"), list):
        for item in data["items"]:
            if isinstance(item, dict):
                leaked = FORBIDDEN_FORMAL_KEYS & set(item.keys())
                check(not leaked, f"正式卷禁止包含答案字段: {sorted(leaked)}")

    error = next(V.iter_errors(data), None)
    if error:
        raise ValueError("结构或字段错误 " + str(list(error.absolute_path)) + " / " + str(error.validator))

    seen_ids = set()
    total_points = 0
    for item in data["items"]:
        iid = item["id"]
        check(iid not in seen_ids, f"重复题号: {iid}")
        seen_ids.add(iid)
        pts = item.get("points", 0)
        total_points += pts
        if kind == "quiz-group" and "options" in item:
            check(isinstance(item.get("multi"), bool), f"选择题须指定 multi: {iid}")
        if kind == "question-bank":
            opts = item["options"]
            key = item["key"]
            check(all(k in opts for k in key), f"答案键不在选项内: {iid}")
            check(item["multi"] or len(key) == 1, f"单选题答案键须为 1 项: {iid}")
    if kind in ("quiz-group", "answer-sheet"):
        check(data["target"] <= total_points, "目标分超出总分")
    return data


def render_html(data, template_path=None):
    validate_ui_data(data)
    tpl = Path(template_path or TEMPLATE_PATH).read_text(encoding="utf-8")
    check("@@DATA@@" in tpl, "模板缺少 @@DATA@@ 占位符")
    return tpl.replace("@@DATA@@", escape_inline_json(data))


def render_file(input_path, output_path):
    in_p = Path(input_path)
    out_p = Path(output_path)
    check(in_p.stat().st_size <= 16 * 1024 * 1024, "输入文件过大")
    check(not out_p.exists(), f"拒绝覆盖已有文件: {out_p}")
    data = json.loads(
        in_p.read_text(encoding="utf-8-sig"),
        object_pairs_hook=pairs,
        parse_constant=lambda _: check(False, "非法数字"),
    )
    html = render_html(data)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with out_p.open("x", encoding="utf-8", newline="\n") as fh:
        fh.write(html)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Generate standalone offline HTML from validated JSON")
    parser.add_argument("input")
    parser.add_argument("output")
    args = parser.parse_args()
    try:
        render_file(args.input, args.output)
        print("OK")
    except (ValueError, OSError) as exc:
        sys.exit("未完成: " + str(exc))


if __name__ == "__main__":
    main()
