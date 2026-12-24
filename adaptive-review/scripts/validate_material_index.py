"""Local semantic validator for adaptive-material-index-1.0 JSON files."""
import json
import sys
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "assets/material-index-schema.json").read_text(encoding="utf-8")
)
V = Draft202012Validator(SCHEMA, format_checker=FormatChecker())


def check(ok, message):
    if not ok:
        raise ValueError(message)


def pairs(items):
    check(len(dict(items)) == len(items), "重复 JSON 键")
    return dict(items)


def load(path):
    p = Path(path)
    check(p.stat().st_size <= 16 * 1024 * 1024, "索引文件过大")
    return validate(
        json.loads(
            p.read_text(encoding="utf-8-sig"),
            object_pairs_hook=pairs,
            parse_constant=lambda _: check(False, "非法数字"),
        )
    )


def validate(d):
    error = next(V.iter_errors(d), None)
    if error:
        raise ValueError("结构或字段错误 " + str(list(error.absolute_path)) + " / " + str(error.validator))

    sources = {}
    for src in d["sources"]:
        sid = src["source_id"]
        check(sid not in sources, f"重复 source_id: {sid}")
        sources[sid] = src

    for src in sources.values():
        for rel in src.get("related_sources") or []:
            check(rel in sources, f"无效 related_sources 引用: {rel}")

    enum_n = d.get("enumerated_count")
    read_n = d.get("read_count")
    if enum_n is not None and read_n is not None:
        check(read_n <= enum_n, "read_count 不得大于 enumerated_count")
    if enum_n is not None:
        check(len(sources) <= enum_n or len(sources) == enum_n, "索引条目数与 enumerated_count 不一致")
        check(enum_n >= len(sources), "enumerated_count 小于已索引资料数")

    unavail_set = set(d["unavailable_items"])
    if d["coverage_status"] == "complete_for_visible_scope":
        for src in sources.values():
            check(src["read_state"] != "listed_only", f"完整覆盖不得包含 listed_only 资料: {src['source_id']}")
            check(src["status"] != "unconfirmed", f"完整覆盖不得包含 unconfirmed 资料: {src['source_id']}")
            if src["read_state"] == "unavailable" or src["status"] == "unavailable":
                check(
                    src["source_id"] in unavail_set or src["title"] in unavail_set,
                    f"不可访问资料未登记在 unavailable_items: {src['source_id']}",
                )

    item_ids = set()
    for item in d.get("past_exam_index") or []:
        iid = item["item_id"]
        check(iid not in item_ids, f"重复题源 item_id: {iid}")
        item_ids.add(iid)
        sid = item["source_id"]
        check(sid in sources, f"题源引用未知 source_id: {sid}")
        check(bool(item["locator"].strip()), f"题源缺少定位: {iid}")
        if item["source_level"] == "verified_past":
            check("past_exam" in sources[sid]["categories"], f"verified_past 须关联 past_exam 资料: {iid}")

    return d


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) != 2:
        sys.exit("validate_material_index.py FILE")
    try:
        load(sys.argv[1])
        print("OK")
    except (ValueError, OSError) as exc:
        sys.exit("未完成: " + str(exc))


if __name__ == "__main__":
    main()
