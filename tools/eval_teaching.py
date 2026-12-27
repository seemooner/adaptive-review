"""Offline structural validator for synthetic teaching evals and multi-platform rule matrix.

Default mode is 100% offline (zero network calls, safe for CI).
Live LLM evaluations are strictly manual-only and require --live --confirm-paid-eval.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_CATEGORIES = {
    "calculation_steps",
    "hint_ladder",
    "independent_scoring",
    "mistake_variant",
    "delayed_review",
    "stop_training",
    "subjective_review",
    "blind_privacy",
}
REQUIRED_MATRIX_TOKENS = (
    "review_book.py",
    "15-blind-review.md",
    "mobile_backup.py",
    "convert_sheet.py",
    "merge_progress.py",
    "render_ui.py",
    "validate_material_index.py",
    "export_progress.py",
    "chat_only",
    "page_memory",
    "text_or_file_copy",
    "verified_persistent",
    "adaptive-review-mobile-text-1.2",
    "adaptive-material-index-1.0",
    "L0–L4",
    ">=24h",
)


def validate_evals(evals_path: Path, matrix_path: Path) -> str:
    data = json.loads(evals_path.read_text(encoding="utf-8"))
    if data.get("format") != "adaptive-review-synthetic-evals-1.0":
        raise ValueError("Invalid synthetic evals format marker")
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("synthetic-evals cases must be a non-empty list")

    seen_ids = set()
    seen_cats = set()
    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError(f"Case[{idx}] must be an object")
        cid = case.get("id")
        if not isinstance(cid, str) or not cid.strip() or cid in seen_ids:
            raise ValueError(f"Duplicate or empty case id: {cid!r}")
        seen_ids.add(cid)
        cat = case.get("category")
        if not isinstance(cat, str) or not cat.strip():
            raise ValueError(f"Case {cid} missing category")
        seen_cats.add(cat)
        for field in ("platforms", "inputs", "allowed_outcomes", "failure_conditions", "invariants"):
            val = case.get(field)
            if not isinstance(val, list) or not val or not all(isinstance(x, str) and x.strip() for x in val):
                raise ValueError(f"Case {cid} field '{field}' must be non-empty list of strings")

    missing_cats = sorted(REQUIRED_CATEGORIES - seen_cats)
    if missing_cats:
        raise ValueError(f"Missing required eval categories: {missing_cats}")

    matrix_text = matrix_path.read_text(encoding="utf-8")
    missing_tokens = [tok for tok in REQUIRED_MATRIX_TOKENS if tok not in matrix_text]
    if missing_tokens:
        raise ValueError(f"docs/rule-matrix.md missing required references: {missing_tokens}")

    return f"OK: {len(cases)} synthetic eval cases and rule matrix verified offline"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Validate synthetic teaching evals and rule matrix")
    parser.add_argument("--evals", default=str(ROOT / "tools" / "synthetic-evals.json"))
    parser.add_argument("--matrix", default=str(ROOT / "docs" / "rule-matrix.md"))
    parser.add_argument("--live", action="store_true", help="Manual-only paid model evaluation guard")
    parser.add_argument("--confirm-paid-eval", action="store_true", help="Required alongside --live")
    args = parser.parse_args(argv)

    try:
        msg = validate_evals(Path(args.evals), Path(args.matrix))
        if args.live:
            if not args.confirm_paid_eval:
                raise ValueError(
                    "Refusing to run --live without --confirm-paid-eval; live model evals are manual-only."
                )
            print(msg)
            print(
                "Live mode requires attaching a user-selected model adapter manually; "
                "this repository runner makes zero paid API calls by default."
            )
            return 0
        print(msg)
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
