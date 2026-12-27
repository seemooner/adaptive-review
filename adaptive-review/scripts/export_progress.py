"""Export validated progress with local position-only privacy and leak scanning."""
import argparse
import re
import sys
from validate_progress import check, ensure_utf8_stdio, load, run, save

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
ID_CARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
LABELED_PII_RE = re.compile(r"(学号|工号|手机号|身份证|姓名)\s*[:：=]?\s*[A-Za-z0-9\u4e00-\u9fff]{2,}")
ANSWER_LEAK_RE = re.compile(r"(参考答案|标准答案|正确答案|评分标准)")


def _scan_text(path, text, check_leak=False):
    findings = []
    if not isinstance(text, str) or not text:
        return findings
    if EMAIL_RE.search(text):
        findings.append({"path": path, "category": "email"})
    if PHONE_RE.search(text):
        findings.append({"path": path, "category": "phone"})
    if ID_CARD_RE.search(text):
        findings.append({"path": path, "category": "id_card"})
    if LABELED_PII_RE.search(text):
        findings.append({"path": path, "category": "student_id_label"})
    if check_leak and ANSWER_LEAK_RE.search(text):
        findings.append({"path": path, "category": "possible_answer_leak"})
    return findings


def scan_privacy_and_leaks(data):
    """Scan only free-text whitelist fields; return field paths and categories only."""
    findings = []
    active = data.get("quiz")
    has_unlocked = bool(active and active.get("state") in ("draft", "paused"))
    quizzes = list(data.get("quiz_history") or []) + ([active] if active else [])
    for qi, qz in enumerate(quizzes):
        is_draft_quiz = qz.get("state") in ("draft", "paused")
        prefix = "quiz" if qz is active else f"quiz_history[{qi}]"
        for j, q in enumerate(qz.get("questions") or []):
            findings.extend(_scan_text(f"{prefix}.questions[{j}].prompt", q.get("prompt"), check_leak=is_draft_quiz))

    for i, a in enumerate(data.get("attempts") or []):
        findings.extend(_scan_text(f"attempts[{i}].original_answer", a.get("original_answer"), check_leak=has_unlocked))
        findings.extend(_scan_text(f"attempts[{i}].feedback", a.get("feedback"), check_leak=has_unlocked))

    for field in ("quick_notes", "unfinished_tasks", "legacy_notes"):
        for i, val in enumerate(data.get(field) or []):
            findings.extend(_scan_text(f"{field}[{i}]", val, check_leak=has_unlocked))

    for i, c in enumerate(data.get("corrections") or []):
        findings.extend(_scan_text(f"corrections[{i}].reason", c.get("reason"), check_leak=has_unlocked))
        findings.extend(_scan_text(f"corrections[{i}].impact", c.get("impact"), check_leak=has_unlocked))

    for i, r in enumerate(data.get("grading_revisions") or []):
        findings.extend(_scan_text(f"grading_revisions[{i}].reason", r.get("reason"), check_leak=has_unlocked))
    return findings


# Blind review is an explicit allowlist, separate from exporting a full progress file.
REVIEW_META_RE = re.compile(
    r"(?:历史成绩|得分|原分|总分|评语|考号|班级|学校|邮箱|电话|地址|"
    r"student\s*id|name|score|feedback)\s*[:：=][^\r\n，,；;。]*", re.I)
REVIEW_PATTERNS = (EMAIL_RE, PHONE_RE, ID_CARD_RE, LABELED_PII_RE, REVIEW_META_RE)


def scan_review_text(book):
    """Use indices only. Even field contents such as reviewer handles are private."""
    findings = scan_privacy_and_leaks(book["base"])

    def visit(path, value):
        if isinstance(value, dict):
            for key, child in value.items():
                visit(f"{path}.{key}", child)
        elif isinstance(value, list):
            for i, child in enumerate(value):
                visit(f"{path}[{i}]", child)
        elif isinstance(value, str):
            findings.extend(_scan_text(path, value, check_leak=True))
            if REVIEW_META_RE.search(value):
                findings.append({"path": path, "category": "possible_identity_or_grade"})

    visit("rubrics", book["rubrics"])
    visit("entries", book["entries"])
    return findings


def blind_payload(question, answer, points, redactions, *, reviewed=False):
    """No IDs, score history, reasons, reviewer data, metadata or network calls."""
    check(reviewed is True, "请人工核对脱敏范围后再传 --reviewed")
    check(isinstance(redactions, list) and all(isinstance(x, str) and x.strip() for x in redactions),
          "额外遮盖词须为非空字符串数组")

    def scrub(raw):
        for token in sorted(redactions, key=len, reverse=True):
            raw = raw.replace(token, "[已遮盖]")
        for pattern in REVIEW_PATTERNS:
            raw = pattern.sub("[已遮盖]", raw)
        return raw

    aliases = {p["point_id"]: f"P{i}" for i, p in enumerate(points, 1)}
    rubric = [
        dict(point_id=aliases[p["point_id"]], description=scrub(p["description"]),
             points=p["points"], critical=p.get("critical", False),
             depends_on=[aliases[k] for k in p.get("depends_on", [])])
        for p in points
    ]
    return {"prompt": scrub(question["prompt"]), "rubric": rubric, "original_answer": scrub(answer)}


def _format_findings(findings):
    if not findings:
        return "未发现明显敏感信息或泄题线索。"
    lines = ["隐私/泄题预检告警（仅显示字段位置，不回显原文）："]
    for item in findings:
        lines.append(f"- {item['path']} [{item['category']}]")
    return "\n".join(lines)


def main():
    ensure_utf8_stdio()
    p = argparse.ArgumentParser()
    p.add_argument("source")
    p.add_argument("output", nargs="?")
    p.add_argument("--scan-only", action="store_true")
    p.add_argument("--reviewed", action="store_true")
    args = p.parse_args()
    data = load(args.source)
    findings = scan_privacy_and_leaks(data)
    print(_format_findings(findings))
    if args.scan_only:
        return
    check(args.reviewed, "请先检查隐私、同题历史与自由文本中的答案，再传 --reviewed")
    check(bool(args.output), "请指定输出新文件路径，或传 --scan-only")
    save(data, args.output)


if __name__ == "__main__":
    run(main)
