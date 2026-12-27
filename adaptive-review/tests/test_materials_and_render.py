"""Tests for Stage 04 material index validation and standalone HTML generation."""
import json
import re
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import convert_sheet as cs  # noqa: E402
import render_ui as ru  # noqa: E402
import validate_material_index as vmi  # noqa: E402
from test_progress import sample, validate  # noqa: E402


def sample_index():
    return {
        "format": "adaptive-material-index-1.0",
        "index_version": 1,
        "scope": "演示统计 第一章",
        "visible_scope": "当前笔记本可见 2 份来源",
        "coverage_status": "partial",
        "checked_at": "2026-12-24T09:00:00Z",
        "enumerated_count": 2,
        "read_count": 2,
        "unavailable_items": [],
        "sources": [
            {
                "source_id": "src-01",
                "title": "demo-lecture.txt",
                "locator": "来源1 · 第1段",
                "courses": ["演示统计"],
                "categories": ["lecture"],
                "chapters": ["第一章"],
                "read_state": "read_for_scope",
                "evidence": "正文讲解算术平均数定义",
                "status": "active",
                "related_sources": ["src-02"],
            },
            {
                "source_id": "src-02",
                "title": "demo-practice.txt",
                "locator": "来源2 · 第1段",
                "courses": ["演示统计"],
                "categories": ["practice"],
                "chapters": ["第一章"],
                "read_state": "partial",
                "evidence": "正文标注 AI模拟练习",
                "status": "active",
            },
        ],
        "past_exam_index": [
            {
                "item_id": "pe-01",
                "source_id": "src-02",
                "course": "演示统计",
                "locator": "来源2 · 第1题",
                "year": None,
                "session": None,
                "question_no": None,
                "question_type": "calculation",
                "topic": "算术平均数",
                "points": 5,
                "source_level": "mock",
            }
        ],
    }


def sample_formal_quiz_data(course="示例课程（请替换）", session_id="course-session-01", topic_id="topic-01-01"):
    return {
        "kind": "quiz-group",
        "id": "gen-quiz-01",
        "revision": 1,
        "title": "生成的章节检测",
        "course": course,
        "session_id": session_id,
        "target": 2,
        "rules": "模拟题 · 单选，交卷前保密答案。",
        "items": [
            {
                "id": "gq1",
                "text": "2、4、6 的平均值是？</script>&\u2028检查",
                "chapter": "基础统计",
                "points": 2,
                "multi": False,
                "options": {"A": "2", "B": "4", "C": "6"},
                "topic_ids": [topic_id],
            }
        ],
    }


class MaterialAndRenderTests(unittest.TestCase):
    def test_material_index_validation(self):
        vmi.validate(sample_index())

        # Duplicate source_id
        dup = sample_index()
        dup["sources"].append(deepcopy(dup["sources"][0]))
        self.assertRaises(ValueError, vmi.validate, dup)

        # Broken related_sources
        rel = sample_index()
        rel["sources"][0]["related_sources"] = ["missing"]
        self.assertRaises(ValueError, vmi.validate, rel)

        # complete_for_visible_scope with listed_only source rejected
        comp = sample_index()
        comp["coverage_status"] = "complete_for_visible_scope"
        comp["sources"][1]["read_state"] = "listed_only"
        self.assertRaises(ValueError, vmi.validate, comp)

        # Unknown category rejected
        cat = sample_index()
        cat["sources"][0]["categories"] = ["invalid_cat"]
        self.assertRaises(ValueError, vmi.validate, cat)

        # verified_past referencing practice source rejected
        vp = sample_index()
        vp["past_exam_index"][0]["source_level"] = "verified_past"
        self.assertRaises(ValueError, vmi.validate, vp)

    def test_render_ui_anti_leak_escaping_and_no_overwrite(self):
        data = sample_formal_quiz_data()
        html = ru.render_html(data)
        self.assertIn(r"\u003c/script\u003e", html)
        self.assertIn(r"\u0026", html)
        self.assertIn(r"\u2028", html)
        self.assertNotIn("@@DATA@@", html)

        # Reject formal leaks (item and top level)
        for leak_key, leak_val in (
            ("key", ["B"]),
            ("why", "解析"),
            ("back", "背面"),
            ("reference_answer", "B"),
            ("answer_key", ["B"]),
            ("rubric", {"criteria": []}),
            ("private_rubric", {"criteria": []}),
            ("rubric_items", []),
            ("solution", "步骤"),
            ("reference_solution", "步骤"),
            ("scoring_rules", "细则"),
        ):
            bad = deepcopy(data)
            bad["items"][0][leak_key] = leak_val
            self.assertRaises(ValueError, ru.render_html, bad)
        for top_key in ("rubric", "private_rubric", "answer_key", "reference_answers"):
            bad = deepcopy(data)
            bad[top_key] = {"secret": True}
            self.assertRaises(ValueError, ru.render_html, bad)

        # Reject duplicate id & excessive target
        dup = deepcopy(data)
        dup["items"].append(deepcopy(dup["items"][0]))
        self.assertRaises(ValueError, ru.render_html, dup)
        over = deepcopy(data)
        over["target"] = 99
        self.assertRaises(ValueError, ru.render_html, over)

        # Exclusive write (refuses overwrite)
        with tempfile.TemporaryDirectory() as tmp:
            in_p = Path(tmp) / "quiz.json"
            out_p = Path(tmp) / "quiz.html"
            in_p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            ru.render_file(in_p, out_p)
            self.assertTrue(out_p.is_file())
            self.assertRaises(ValueError, ru.render_file, in_p, out_p)

    def test_rendered_formal_html_roundtrips_back_to_course(self):
        course = sample()
        course["quiz"].update(state="graded", current_round=1, submission_id="sub-01")
        course["attempts"][0].update(
            status="submitted",
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-12-23T08:00:00Z",
        )
        data = sample_formal_quiz_data(
            course=course["meta"]["course"],
            session_id=course["session_id"],
            topic_id=course["topics"][0]["id"],
        )
        html = ru.render_html(data)
        match = re.search(r"const DATA=(.*);", html)
        self.assertIsNotNone(match)
        embedded = json.loads(match.group(1))
        receipt = {"id": "sub-gen-01", "at": "2026-12-24T09:30:00Z"}
        snapshot = {
            "format": "adaptive-ui-1.2",
            "data": embedded,
            "answers": {"q0": ["B"]},
            "history": [{"round": 1, "receipt": receipt, "answers": {"q0": ["B"]}}],
            "round": 1,
            "current": 0,
            "fold": [],
            "star": [],
            "order": [0],
            "filters": ["全部", "全部章节", "全部题型"],
            "state": "pending",
            "receipt": receipt,
        }
        updated = cs.import_into_course(snapshot, course)
        validate(updated)
        self.assertEqual(updated["quiz"]["id"], "gen-quiz-01")
        self.assertEqual(updated["quiz"]["questions"][0]["topic_ids"], ["topic-01-01"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
