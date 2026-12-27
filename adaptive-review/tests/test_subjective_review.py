"""Synthetic, offline end-to-end tests of the v1.5 review candidate."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from export_progress import scan_review_text
from merge_progress import merge
from migrate_progress import migrate_1_2_to_1_3
from review_book import append_review, blind, create_book, eligibility, snapshot
from subjective_review import locate, normalized
from test_progress import sample
from test_schema_1_3 import sample_1_3
from validate_progress import load, validate


def course(answer="质量为 １.５  kg"):
    d = sample()
    d["quiz"].update(rubric_version="r1", state="pending", current_round=1, submission_id="receipt")
    d["attempts"][0].update(status="pending", original_answer=answer, submitted_at="2026-10-01T10:00:00Z")
    return migrate_1_2_to_1_3(d)


def rubric():
    return dict(quiz_id="z", quiz_revision=1, question_id="q", rubric_version="r1", points=[
        dict(point_id="value", description="给出数值", points=0.7, critical=True),
        dict(point_id="unit", description="给出相应单位", points=0.3, depends_on=["value"]),
    ])


def request(n=1, **changes):
    r = dict(review_id=f"r{n}", previous=f"r{n-1}" if n > 1 else None, attempt_id="a",
             action="initial" if n == 1 else "review", reviewer=f"R{n}", session=f"S{n}",
             kind="model", independent=n > 1, recorded_at=f"2026-10-05T10:00:0{n}Z", reason="完整核对",
             findings=[dict(point_id="value", quote="1.5", hit=True, semantic="supports", reason="数值正确"),
                       dict(point_id="unit", quote="kg", hit=True, semantic="equivalent", reason="单位等价")])
    r.update(changes)
    return r


def first():
    return append_review(create_book(course(), [rubric()]), request())


class ReviewTests(unittest.TestCase):
    def test_original_offsets_and_normalization(self):
        raw = "甲😀 －１.５\t  kg"
        start, end = locate(normalized(raw), "-1.5 kg")
        self.assertEqual(raw[start:end], "－１.５\t  kg")
        for false in ("+1.5 kg", "-15 kg", "-1.5 g", "-1.5 KG", "1.5 kg", "-1", "  "):
            with self.subTest(false=false), self.assertRaises(ValueError):
                locate(normalized(raw), false)
        self.assertRaises(ValueError, locate, normalized("甲甲"), "甲")
        self.assertEqual(locate(normalized("甲甲"), "甲", 1), [1, 2])

    def test_rubric_limits(self):
        for change in [dict(points=True), dict(points=0), dict(points=1), dict(points=float("inf")),
                       dict(depends_on=["unit"]), dict(depends_on=["ghost"]), dict(point_id="unit")]:
            rule = rubric()
            rule["points"][0].update(change)
            self.assertRaises(ValueError, create_book, course(), [rule])
        for key, val in (("quiz_id", "other"), ("quiz_revision", True), ("rubric_version", "changed")):
            self.assertRaises(ValueError, create_book, course(), [dict(rubric(), **{key: val})])
        self.assertRaises(ValueError, create_book, sample(), [rubric()])

    def test_forged_quote_and_point_injection(self):
        book = create_book(course(), [rubric()])
        for change in [dict(point_id="unknown"), dict(point_id="unit"), dict(hit=1), dict(score=99),
                       dict(quote=""), dict(quote="2 kg"), dict(start=0), dict(reason="")]:
            r = request()
            r["findings"][0].update(change)
            self.assertRaises(ValueError, append_review, book, r)
        self.assertEqual(book["entries"], [])

    def test_dependency_and_miss(self):
        r = request()
        r["findings"][0] = dict(point_id="value", hit=False, semantic="absent", reason="未说明")
        result = append_review(create_book(course(), [rubric()]), r)["entries"][0]["result"]
        self.assertEqual(result["score"], 0)
        self.assertIsNone(result["points"][0]["span"])
        self.assertFalse(result["points"][1]["credited"])

    def test_idempotent_replay_and_revision_link(self):
        book = first()
        self.assertEqual(book, append_review(book, request()))
        out = append_review(book, request(2))
        self.assertEqual(append_review(out, request()), out)
        self.assertRaises(ValueError, append_review, out, request(2, reason="冲突"))
        self.assertRaises(ValueError, append_review, out, request(3, previous="r1"))
        for _ in range(2):
            d = snapshot(out)
            self.assertEqual(d["attempts"][0]["original_answer"], course()["attempts"][0]["original_answer"])
            self.assertEqual(d["attempts"][0]["eval_source"], "model_audited")
            self.assertEqual(d["topics"][0]["evidence_attempt_ids"], ["a"])
            self.assertEqual([r["supersedes"] for r in d["grading_revisions"]], [None, "review-r1"])
            self.assertEqual(d["quiz"]["state"], "graded")
            validate(d)
        out["entries"][0]["result"]["points"][0]["span"] = [0, 1]
        self.assertRaises(ValueError, snapshot, out)

    def test_self_check_never_independent(self):
        for change in [dict(reviewer="R1"), dict(session="S1"), dict(independent=False)]:
            out = append_review(first(), request(2, **change))
            self.assertEqual(snapshot(out)["attempts"][0]["grading_status"], "provisional")
            self.assertIn("self_check", out["entries"][-1]["result"]["flags"])

    def test_negation_is_not_semantic_support(self):
        rule = rubric()
        rule["points"] = [dict(point_id="claim", description="无条件加速反应", points=1)]
        book = create_book(course("温度升高并不一定加速反应"), [rule])
        row = dict(point_id="claim", hit=True, quote="加速反应", semantic="supports", reason="找到了")
        book = append_review(book, request(findings=[row]))
        out = append_review(book, request(2, findings=[row]))
        self.assertIn("context_required", out["entries"][-1]["result"]["flags"])
        self.assertEqual(snapshot(out)["attempts"][0]["grading_status"], "provisional")
        row = dict(row, hit=False, semantic="contradicts", reason="有否定限制")
        out = append_review(book, request(2, findings=[row]))
        self.assertEqual(snapshot(out)["attempts"][0]["grading_status"], "disputed")

    def test_disagreement_never_averaged_and_human_resolution(self):
        r = request(2)
        r["findings"][0].update(hit=False, semantic="absent")
        book = append_review(first(), r)
        self.assertIn("critical_conflict", book["entries"][-1]["result"]["flags"])
        self.assertEqual(book["entries"][-1]["result"]["candidate_score"], 0)
        d = snapshot(book)
        self.assertEqual(d["attempts"][0]["score"], 1)
        self.assertEqual(d["attempts"][0]["grading_status"], "disputed")
        self.assertEqual(d["topics"][0]["evidence_attempt_ids"], [])
        self.assertRaises(ValueError, append_review, book, request(3, action="resolve"))
        self.assertRaises(ValueError, append_review, book, request(3, action="resolve", kind="human", session="S1"))
        out = append_review(book, request(3, action="resolve", kind="human", findings=r["findings"]))
        a = snapshot(out)["attempts"][0]
        self.assertEqual((a["eval_source"], a["grading_status"], a["score"]), ("human_verified", "verified", 0))

    def test_uncertainty_exposure_and_promotion_status(self):
        pending = request(2, borderline=True)
        pending["findings"][0].update(semantic="unclear", hit=False)
        self.assertEqual(eligibility(append_review(first(), pending), "a")["grading_status"], "provisional")
        for phase in ("pre_submit", "post_submit", "unknown"):
            base = course()
            base["attempts"][0].update(answer_revealed=True, exposure_phase=phase)
            book = append_review(append_review(create_book(base, [rubric()]), request()), request(2))
            result = eligibility(book, "a")
            self.assertEqual(result["topics"][0]["verified_success"], phase == "post_submit")
            self.assertIn("promotion_check", result["reviews"][0]["flags"])

    def test_appeal_suspends_and_keeps_history(self):
        book = append_review(first(), request(2))
        appeal = request(3, action="appeal", independent=False, kind="human")
        del appeal["findings"]
        d = snapshot(append_review(book, appeal))
        self.assertEqual([r["grading_status"] for r in d["grading_revisions"]],
                         ["provisional", "verified", "disputed"])
        self.assertEqual(d["topics"][0]["evidence_attempt_ids"], [])

    def test_direct_appeal_of_previous_grade(self):
        d = sample_1_3()
        d["quiz"]["rubric_version"] = "r1"
        rule = rubric()
        rule["points"] = [dict(point_id="value", points=1, description="质量")]
        appeal = request(action="appeal", attempt_id="a1", kind="human")
        del appeal["findings"]
        book = append_review(create_book(d, [rule]), appeal)
        self.assertTrue(eligibility(book, "a1")["topics"][0]["paused"])
        row = dict(point_id="value", hit=True, quote="1000 g", semantic="equivalent", reason="等于一千克")
        decision = request(2, attempt_id="a1", action="resolve", kind="human", findings=[row])
        out = snapshot(append_review(book, decision))
        self.assertEqual([r["grading_status"] for r in out["grading_revisions"]],
                         ["verified", "disputed", "verified"])
        self.assertEqual(out["topics"][0]["independent_success_count"], 2)

    def test_existing_mastery_and_old_mark(self):
        d = sample_1_3()
        d["quiz"]["rubric_version"] = "r1"
        rule = rubric()
        rule["points"] = [dict(point_id="value", points=1, description="质量")]
        book = create_book(d, [rule])
        row = dict(point_id="value", hit=False, semantic="absent", reason="更正")
        out = snapshot(append_review(book, request(attempt_id="a1", findings=[row])))
        self.assertEqual(out["grading_revisions"][0]["score"], 1)
        self.assertEqual(out["topics"][0]["mastery"], "proficient")
        self.assertEqual(out["topics"][0]["independent_success_count"], 1)
        self.assertEqual(d["topics"][0]["mastery"], "mastered")

    def test_partial_round_and_drafts(self):
        d = course()
        d["quiz"]["questions"].append(dict(d["quiz"]["questions"][0], id="q2"))
        d["quiz"]["question_order"].append("q2")
        d["attempts"].append(dict(d["attempts"][0], id="b", question_id="q2"))
        book = create_book(d, [rubric(), dict(rubric(), question_id="q2")])
        book = append_review(book, request())
        self.assertRaises(ValueError, snapshot, book)
        full = append_review(book, request(review_id="other", attempt_id="b"))
        self.assertEqual(snapshot(full)["quiz"]["state"], "graded")
        draft = migrate_1_2_to_1_3(sample())
        draft["quiz"]["rubric_version"] = "r1"
        book = create_book(draft, [rubric()])
        self.assertRaises(ValueError, append_review, book, request())
        self.assertRaises(ValueError, blind, book, "a", [], reviewed=True)

    def test_blind_allowlist_and_position_only(self):
        d = course("质量为 1.5 kg，姓名：张某，test@example.com，得分：80，李某")
        d["quiz"]["questions"][0]["prompt"] += " 13800138000"
        rule = rubric()
        rule["points"][0]["description"] += " 学号：ABC987"
        book = append_review(create_book(d, [rule]), request(reason="private@example.com"))
        self.assertRaises(ValueError, blind, book, "a", [])
        packet = blind(book, "a", ["李某"], reviewed=True)
        self.assertEqual(set(packet), {"prompt", "rubric", "original_answer"})
        self.assertEqual(packet["rubric"][1]["depends_on"], ["P1"])
        content = json.dumps(packet, ensure_ascii=False)
        for secret in ("张某", "李某", "ABC987", "13800138000", "80", "example.com",
                       "score", "grading_status", "reviewer", "reason", "session", "receipt"):
            self.assertNotIn(secret, content)
        warnings = json.dumps(scan_review_text(book))
        self.assertIn("entries[0].request.reason", warnings)
        self.assertNotIn("example.com", warnings)

    def test_replay_detects_modified_rules_or_reason(self):
        book = first()
        for change in ("rubric", "answer", "reason"):
            changed = deepcopy(book)
            if change == "rubric":
                changed["rubrics"][0]["points"][0]["description"] = "替换评分依据"
            elif change == "answer":
                changed["base"]["attempts"][0]["original_answer"] += "又加了一句"
            else:
                changed["entries"][0]["request"]["reason"] = "替换理由"
            self.assertRaises(ValueError, snapshot, changed)

    def test_blind_return_maps_aliases_and_preserves_review(self):
        r = request(2, blind_ids=True)
        for i, row in enumerate(r["findings"], 1):
            row["point_id"] = f"P{i}"
        book = append_review(first(), r)
        self.assertEqual(book["entries"][-1]["result"]["points"][0]["point_id"], "value")
        self.assertEqual(snapshot(book)["attempts"][0]["grading_status"], "verified")
        self.assertEqual(r["findings"][0]["point_id"], "P1")
        r["findings"][0]["point_id"] = "P3"
        self.assertRaises(ValueError, append_review, first(), r)

    def test_old_snapshot_cannot_revive_appealed_credit(self):
        verified = append_review(first(), request(2))
        old = snapshot(verified)
        appeal = request(3, action="appeal", independent=False)
        del appeal["findings"]
        new = snapshot(append_review(verified, appeal))
        for left, right in ((old, new), (new, old)):
            out = merge(left, right)
            self.assertEqual(out["attempts"][0]["grading_status"], "disputed")
            self.assertEqual(out["topics"][0]["evidence_attempt_ids"], [])
            self.assertEqual(len(out["grading_revisions"]), 3)

    def test_offline_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp)
            for name, data in [("base", course()), ("rules", [rubric()]), ("assessment", request())]:
                (files / name).write_text(json.dumps(data), encoding="utf8")

            def invoke(*args, fails=False):
                r = subprocess.run([sys.executable, ROOT / "scripts/review_book.py", *args], cwd=tmp,
                                   capture_output=True, encoding="utf8")
                self.assertEqual(bool(r.returncode), fails, r.stdout + r.stderr)

            invoke("init", "base", "rules", "book")
            invoke("append", "book", "assessment", "new")
            invoke("scan", "new")
            invoke("status", "new", "a")
            invoke("blind", "new", "a", "packet", fails=True)
            self.assertFalse((files / "packet").exists())
            invoke("blind", "new", "a", "packet", "--reviewed")
            invoke("snapshot", "new", "p", "--reviewed")
            invoke("snapshot", "new", "p", "--reviewed", fails=True)
            self.assertEqual(load(files / "p")["attempts"][0]["grading_status"], "provisional")
