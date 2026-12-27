"""Exercise the five standalone demo pages in real Chromium.

Run from any directory after installing playwright and its Chromium browser:
  python -m playwright install --with-deps chromium
  python tools/test-browser.py

Optional: PLAYWRIGHT_CHROMIUM_EXECUTABLE=/path/to/chromium
Uses only bundled examples and browser-created synthetic backups.
"""
import copy
import json
import os
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


REPO_ROOT = Path(__file__).resolve().parents[1]
UI = REPO_ROOT / "adaptive-review" / "assets" / "ui"
sys.path.insert(0, str(REPO_ROOT / "adaptive-review" / "scripts"))
import mobile_backup as mb  # noqa: E402
VIEWPORTS = {
    "desktop": {"viewport": {"width": 1280, "height": 900}},
    **{
        f"mobile-{width}": {
            "viewport": {"width": width, "height": height},
            "is_mobile": True,
            "has_touch": True,
            "device_scale_factor": 2,
        }
        for width, height in [(320, 640), (390, 844), (430, 932)]
    },
}


class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        cls.browser = cls.playwright.chromium.launch(
            headless=True, **({"executable_path": executable} if executable else {})
        )
        cls.addClassCleanup(cls.browser.close)
        print(f"Chromium {cls.browser.version}", flush=True)

    @contextmanager
    def demo(self, name, mode):
        context = self.browser.new_context(
            **VIEWPORTS[mode], locale="zh-CN", accept_downloads=True
        )
        errors, requests, dialogs = [], [], []
        page = context.new_page()
        width = VIEWPORTS[mode]["viewport"]["width"]
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))

        def reject_external(route):
            requests.append(route.request.url)
            route.abort()

        context.route("http://**/*", reject_external)
        context.route("https://**/*", reject_external)
        try:
            page.goto((UI / (name + ".html")).as_uri())
            expect(page.locator("h1")).not_to_be_empty()
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),
                                 width + 1, "Unexpected page overflow")
            yield page
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),
                                 width + 1, "Unexpected page overflow after interaction")
            self.assertEqual(errors, [], "Uncaught JavaScript errors")
            self.assertEqual(requests, [], "Unexpected external network requests")
            self.assertEqual(dialogs, [], "Unexpected native browser dialog")
        finally:
            context.close()

    def press(self, page, locator, mode):
        if VIEWPORTS[mode].get("has_touch", False):
            locator.tap()
        else:
            locator.click()

    def button(self, page, name, mode):
        self.press(page, page.get_by_role("button", name=name, exact=True), mode)

    def choose(self, page, question, option, mode):
        control = page.locator(f'input[name="{question}"][value="{option}"]')
        self.press(page, control.locator(".."), mode)
        expect(control).to_be_checked()

    def backup(self, page, mode):
        with page.expect_download() as event:
            self.button(page, "下载完整备份", mode)
        return json.loads(event.value.path().read_text(encoding="utf-8"))

    def confirm_modal(self, page, button_name, mode, width=None):
        modal = page.locator("#modal")
        expect(modal).to_be_visible()
        if width is not None:
            self.assertLessEqual(
                page.evaluate("document.documentElement.scrollWidth"),
                width + 1,
                "Modal caused horizontal overflow",
            )
        self.press(page, modal.get_by_role("button", name=button_name, exact=True), mode)
        expect(modal).to_be_hidden()

    def import_backup(self, page, data, *, accept=False, mode="desktop"):
        page.locator("#file").set_input_files({
            "name": "synthetic-backup.json",
            "mimeType": "application/json",
            "buffer": json.dumps(data, ensure_ascii=False).encode("utf-8"),
        })
        if accept:
            self.confirm_modal(page, "确认恢复", mode)

    def test_quiz_formal_rounds_and_restore(self):
        for mode in VIEWPORTS:
            with self.subTest(viewport=mode), self.demo("quiz-group", mode) as page:
                expect(page.locator("#info")).to_contain_text("0/8 已答")
                self.choose(page, "q0", "A", mode)
                self.choose(page, "q0", "B", mode)
                expect(page.locator('input[name="q0"][value="A"]')).not_to_be_checked()
                self.choose(page, "q1", "A", mode)
                self.choose(page, "q1", "C", mode)
                expect(page.locator("#info")).to_contain_text("2/8 已答")
                expect(page.locator("#jump button").nth(0)).to_contain_text("✓")
                expect(page.locator("#jump button").nth(1)).to_contain_text("✓")
                expect(page.locator(".answer")).to_have_count(0)
                expect(page.get_by_role("button", name="核对答案")).to_have_count(0)
                draft = self.backup(page, mode)
                self.assertEqual(draft["answers"], {"q0": ["B"], "q1": ["A", "C"]})
                self.assertEqual(draft["state"], "draft")
                self.assertIsNone(draft["receipt"])
                self.assertEqual(draft["history"], [])
                self.assertTrue(all(not ({"key", "why", "back"} & set(q))
                                    for q in draft["data"]["items"]))

                first = page.locator("main details").nth(0)
                self.press(page, first.get_by_role("button", name="暂存并折叠"), mode)
                expect(first).not_to_have_attribute("open", "")
                self.press(page, page.locator("#jump button").nth(0), mode)
                expect(page.locator('input[name="q0"][value="B"]')).to_be_checked()

                # An invalid single-select backup must not replace the valid draft.
                bad = copy.deepcopy(draft)
                bad["answers"]["q0"] = ["A", "B"]
                self.import_backup(page, bad)
                expect(page.locator("#notice")).to_contain_text("文件不匹配")
                expect(page.locator('input[name="q0"][value="B"]')).to_be_checked()
                self.assertEqual(self.backup(page, mode)["answers"], draft["answers"])

                # A valid restore must reconstruct the controls, not merely accept JSON.
                self.choose(page, "q0", "C", mode)
                page.reload()
                expect(page.locator("#info")).to_contain_text("0/8 已答")
                self.import_backup(page, draft, accept=True, mode=mode)
                expect(page.locator("#notice")).to_contain_text("已恢复")
                expect(page.locator('input[name="q0"][value="B"]')).to_be_checked()

                self.button(page, "确认交卷", mode)
                self.confirm_modal(page, "取消", mode, width=VIEWPORTS[mode]["viewport"]["width"])
                expect(page.locator("#info")).to_contain_text("正式测评")
                expect(page.locator('input[name="q0"][value="B"]')).to_be_enabled()

                self.button(page, "确认交卷", mode)
                self.confirm_modal(page, "确认锁定交卷", mode, width=VIEWPORTS[mode]["viewport"]["width"])
                expect(page.locator("#info")).to_contain_text("已交待批")
                expect(page.locator('input[name="q0"][value="B"]')).to_be_disabled()
                expect(page.get_by_role("button", name="确认交卷", exact=True)).to_have_count(0)
                expect(page.locator("main .answer")).to_contain_text("复制交卷回执")
                expect(page.get_by_role("button", name="复制交卷回执", exact=True)).to_be_visible()
                locked = self.backup(page, mode)
                self.assertEqual(locked["state"], "pending")
                self.assertEqual(locked["history"][0]["answers"], draft["answers"])
                self.assertEqual(locked["receipt"], locked["history"][0]["receipt"])

                self.button(page, "另开一轮", mode)
                expect(page.locator("#info")).to_contain_text("第 2 轮")
                self.choose(page, "q0", "A", mode)
                second = self.backup(page, mode)
                self.assertEqual(second["answers"], {"q0": ["A"]})
                self.assertEqual(second["history"], locked["history"])
                self.assertIsNone(second["receipt"])

            # A second context cannot rely on draft state from the original tab.
            with self.subTest(viewport=mode), self.demo("quiz-group", mode) as page:
                self.import_backup(page, second, accept=True, mode=mode)
                expect(page.locator("#notice")).to_contain_text("已恢复")
                recovered = self.backup(page, mode)
                for field in ("answers", "history", "round", "order", "state", "data", "receipt"):
                    self.assertEqual(recovered[field], second[field])
                # Restore a locked backup and verify UI and history together.
                self.import_backup(page, locked, accept=True, mode=mode)
                expect(page.locator("#notice")).to_contain_text("已恢复")
                expect(page.locator('input[name="q0"][value="B"]')).to_be_disabled()
                restored = self.backup(page, mode)
                self.assertEqual(restored["answers"], locked["answers"])
                self.assertEqual(restored["history"], locked["history"])

    def test_flashcards(self):
        for mode in VIEWPORTS:
            with self.subTest(viewport=mode), self.demo("flashcards", mode) as page:
                expect(page.locator("#info")).to_contain_text("已练 0/3")
                expect(page.locator(".answer")).to_have_count(0)
                self.button(page, "翻面", mode)
                expect(page.locator(".answer")).to_have_text("1 kg = 1000 g。")
                for label in ("忘记", "犹豫", "稳固"):
                    expect(page.get_by_role("button", name=label, exact=True)).to_be_visible()
                self.button(page, "稳固", mode)
                expect(page.locator("#info")).to_contain_text("已练 1/3")
                expect(page.locator("#info")).to_contain_text("自评不计成绩")
                expect(page.locator("h2")).to_contain_text("250 mL")
                expect(page.locator(".answer")).to_have_count(0)
                self.button(page, "上一题", mode)
                expect(page.locator("h2")).to_contain_text("1 kg")
                backup = self.backup(page, mode)
                self.assertEqual(len(backup["history"]), 1)
                self.assertEqual(backup["history"][0]["self"], "稳固")
                self.assertEqual(backup["history"][0]["id"], "m1")

    def test_mobile_offline_recovery(self):
        response = "总价 = 单价 × 数量\n100 × 4 = 400 元"
        for mode, options in VIEWPORTS.items():
            if not options.get("has_touch"):
                continue
            size = options["viewport"]
            with self.subTest(viewport=mode), self.demo("answer-sheet", mode) as page:
                page.context.set_offline(True)
                page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
                page.evaluate("document.execCommand = () => false")
                first = page.locator("main details").first
                first.locator("textarea").fill(response)
                page.set_viewport_size({"width": size["height"], "height": size["width"]})
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), size["height"] + 1)
                expect(first.locator("textarea")).to_have_value(response)
                first.get_by_text("暂存并折叠", exact=True).tap()
                page.locator("#jump button").nth(1).tap()
                page.locator("main textarea").nth(1).fill("待验算")
                page.set_viewport_size(size)
                self.button(page, "复制备份", mode)
                expect(page.locator("#copy")).to_be_visible()
                saved = json.loads(page.locator("#copy").input_value())
                self.assertEqual(saved["answers"], {"q0": response, "q1": "待验算"})
                self.assertEqual(saved["current"], 1)
                self.assertIn(0, saved["fold"])
                self.assertEqual(saved, self.backup(page, mode))
            with self.subTest(restore=mode), self.demo("answer-sheet", mode) as page:
                page.context.set_offline(True)
                self.import_backup(page, saved, accept=True, mode=mode)
                expect(page.locator("#notice")).to_contain_text("已恢复")
                self.assertEqual(self.backup(page, mode), saved)
                page.locator("#jump button").first.tap()
                expect(page.locator("main textarea").first).to_have_value(response)

    def test_answer_sheet(self):
        for mode in VIEWPORTS:
            with self.subTest(viewport=mode), self.demo("answer-sheet", mode) as page:
                response = "R = h²S\n0.30 × 12 kg = 3.6 kg"
                answer = page.locator("main textarea").first
                answer.fill(response)
                expect(page.locator("#info")).to_contain_text("1/3 已答")
                draft = self.backup(page, mode)
                self.assertEqual(draft["answers"]["q0"], response)
                self.assertEqual(draft["state"], "draft")
                self.button(page, "确认交卷", mode)
                self.confirm_modal(page, "确认锁定交卷", mode, width=VIEWPORTS[mode]["viewport"]["width"])
                expect(page.locator("main textarea").first).to_have_attribute("readonly", "")
                self.assertEqual(self.backup(page, mode)["history"][0]["answers"]["q0"], response)

    def test_question_bank(self):
        for mode in VIEWPORTS:
            with self.subTest(viewport=mode), self.demo("question-bank", mode) as page:
                expect(page.locator(".answer")).to_have_count(0)
                self.choose(page, "q0", "A", mode)
                self.button(page, "核对答案", mode)
                expect(page.locator(".answer")).to_contain_text("再想一想")
                expect(page.locator("#info")).to_contain_text("首次答对 0/1")
                self.button(page, "下一题", mode)
                self.button(page, "上一题", mode)
                self.choose(page, "q0", "C", mode)
                self.button(page, "核对答案", mode)
                expect(page.locator(".answer")).to_contain_text("正确")
                expect(page.locator("#info")).to_contain_text("重做答对 1/1")
                backup = self.backup(page, mode)
                self.assertEqual([h["ok"] for h in backup["history"]], [False, True])

    def test_integrity(self):
        for mode in VIEWPORTS:
            with self.subTest(viewport=mode), self.demo("quiz-group", mode) as page:
                draft = self.backup(page, mode)
                draft["order"].reverse()
                self.import_backup(page, draft)
                expect(page.locator("#notice")).to_contain_text("文件不匹配")
            with self.subTest(viewport=mode), self.demo("question-bank", mode) as page:
                self.choose(page, "q0", "A", mode)
                self.button(page, "核对答案", mode)
                bank = self.backup(page, mode)
                self.assertFalse(bank["history"][0]["ok"])
                forged = copy.deepcopy(bank)
                forged["history"][0]["ok"] = True
                self.import_backup(page, forged)
                expect(page.locator("#notice")).to_contain_text("文件不匹配")
                self.assertEqual(self.backup(page, mode)["history"], bank["history"])
            with self.subTest(viewport=mode), self.demo("dashboard", mode) as page:
                self.import_backup(page, bank)
                expect(page.locator("main")).to_contain_text("首次答对 0/1")
                self.import_backup(page, forged)
                expect(page.locator("#notice")).to_contain_text("文件不匹配")
                expect(page.locator("main")).to_contain_text("首次答对 0/1")
                progress = json.loads((UI.parent / "progress-template.json").read_text(encoding="utf8"))
                progress["quiz"] = {"questions": [{"id": "q", "points": 2}]}
                progress["attempts"] = [dict(question_id="q", round=1, status="submitted",
                                             score=1, max_score=2, hint_level=0, answer_revealed=False)]
                for score, rate in [(99, .8), (-1, .8), (1, "bad"), (1, 1.1)]:
                    self.import_backup(page, progress)
                    expect(page.locator("main")).to_contain_text("1 / 2 分")
                    expect(page.locator("#notice")).to_contain_text("已读取")
                    bad = copy.deepcopy(progress)
                    bad["attempts"][0]["score"] = score
                    bad["meta"]["target_score_rate"] = rate
                    self.import_backup(page, bad)
                    expect(page.locator("#notice")).to_contain_text("文件不匹配")
                    expect(page.locator("main")).to_contain_text("1 / 2 分")
                    expect(page.locator("main")).to_contain_text("目标 80%")

    def test_opt_in_local_storage_and_clear(self):
        with self.demo("quiz-group", "mobile-390") as page:
            # Default: memory only, does not survive reload.
            self.choose(page, "q0", "B", "mobile-390")
            page.reload()
            expect(page.locator("#info")).to_contain_text("0/8 已答")

            # Opt-in: persists across reload until explicitly cleared.
            self.button(page, "开启本机暂存", "mobile-390")
            expect(page.locator("#notice")).to_contain_text("已开启本机暂存")
            self.choose(page, "q0", "C", "mobile-390")
            page.reload()
            expect(page.locator("#notice")).to_contain_text("已从本机暂存恢复")
            expect(page.locator('input[name="q0"][value="C"]')).to_be_checked()
            self.button(page, "清除本机暂存", "mobile-390")
            expect(page.locator("#notice")).to_contain_text("已清除本页本机暂存")
            page.reload()
            expect(page.locator("#info")).to_contain_text("0/8 已答")

        with self.demo("quiz-group", "mobile-390") as page:
            page.evaluate("Object.defineProperty(window, 'localStorage', {get(){throw new Error('blocked')}})")
            self.button(page, "开启本机暂存", "mobile-390")
            expect(page.locator("#notice")).to_contain_text("不可用")

    def test_dashboard_revision_integrity(self):
        record = json.loads((UI.parent / "progress-template-1.3.json").read_text(encoding="utf8"))
        record["quiz"] = {"questions": [{"id": "q", "points": 1}, {"id": "b", "points": 1}]}
        grade = dict(score=1, max_score=1, grading_basis="simulated_rubric",
                     eval_source="deterministic", grading_status="verified")
        record["attempts"] = [
            dict(grade, id=qid, question_id=qid, round=1, status="submitted",
                 answer_revealed=False, exposure_phase="none", hint_level=0)
            for qid in ("q", "b")]
        rev = dict(grade, revision_id="r1", attempt_id="q", supersedes=None,
                   reason="checked", recorded_at="2026-12-26T00:00:00Z")
        record["grading_revisions"] = [rev]
        with self.demo("dashboard", "mobile-390") as page:
            self.import_backup(page, record)
            expect(page.locator("main")).to_contain_text("2 / 2 分")
            for change in (dict(score=99, max_score=99), dict(supersedes="missing", score=0),
                           dict(score=0), dict(eval_source="model_single")):
                self.import_backup(page, dict(record, grading_revisions=[dict(rev, **change)]))
                expect(page.locator("#notice")).to_contain_text("文件不匹配")
                expect(page.locator("main")).to_contain_text("2 / 2 分")

    def test_dashboard(self):
        for mode in VIEWPORTS:
            with self.subTest(viewport=mode), self.demo("dashboard", mode) as page:
                expect(page.locator("h2")).to_have_text("查看本地学习记录")
                page.locator("#file").set_input_files(
                    UI.parent / "progress-template.json"
                )
                expect(page.locator("h2")).to_have_text("示例课程（请替换）")
                expect(page.locator("main")).to_contain_text("目标 80%")
                expect(page.locator("main")).to_contain_text("暂无证据")

    def test_preview_exec_copy_receipt_and_paste_restore(self):
        # 1. Three-tier copy fallback & mobile_backup.py receipt parsing on quiz-group
        with self.demo("quiz-group", "mobile-390") as page:
            page.evaluate("""() => {
                window.__execCopied = [];
                Object.defineProperty(navigator, 'clipboard', {
                    value: { writeText: async () => { throw new Error('blocked in preview'); } }
                });
                const orig = document.execCommand?.bind(document);
                document.execCommand = (cmd) => {
                    if (cmd === 'copy') {
                        const ae = document.activeElement;
                        window.__execCopied.push(ae ? ae.value : '');
                        return true;
                    }
                    return orig ? orig(cmd) : false;
                };
            }""")
            self.choose(page, "q0", "B", "mobile-390")
            draft = self.backup(page, "mobile-390")
            self.button(page, "确认交卷", "mobile-390")
            self.confirm_modal(page, "确认锁定交卷", "mobile-390", width=390)
            self.button(page, "复制交卷回执", "mobile-390")
            expect(page.locator("#copy")).to_be_hidden()
            expect(page.locator("#notice")).to_contain_text("交卷回执已复制")
            receipt_text = page.evaluate("window.__execCopied.at(-1)")
            parsed = mb.restore_backup([receipt_text])
            self.assertEqual(parsed["state"], "pending")
            self.assertEqual(parsed["questions"][0]["answer"], "B")

            # Force Tier 3 fallback when execCommand also fails.
            page.evaluate("document.execCommand = () => false")
            self.button(page, "复制交卷回执", "mobile-390")
            expect(page.locator("#copy")).to_be_visible()
            expect(page.locator("#notice")).to_contain_text("请手动复制下方内容")
            self.assertEqual(page.locator("#copy").input_value(), receipt_text)

        # 2. Paste restore on quiz-group without <input type="file">
        with self.demo("quiz-group", "mobile-320") as page:
            self.button(page, "粘贴恢复", "mobile-320")
            modal = page.locator("#modal")
            expect(modal).to_be_visible()
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 321)
            page.locator("#modalInput").fill(json.dumps(draft, ensure_ascii=False))
            self.press(page, modal.get_by_role("button", name="解析恢复", exact=True), "mobile-320")
            self.confirm_modal(page, "确认恢复", "mobile-320", width=320)
            expect(page.locator("#notice")).to_contain_text("已恢复")
            expect(page.locator('input[name="q0"][value="B"]')).to_be_checked()

        # 3. Multiline answer-sheet receipt round-trips through mobile_backup.py
        with self.demo("answer-sheet", "mobile-390") as page:
            page.evaluate("""() => {
                window.__execCopied = [];
                Object.defineProperty(navigator, 'clipboard', { value: undefined });
                document.execCommand = (cmd) => {
                    if (cmd === 'copy') {
                        window.__execCopied.push(document.activeElement?.value || '');
                        return true;
                    }
                    return false;
                };
            }""")
            calc = "R = h²S\n0.30 × 12 = 3.6 kg"
            page.locator("main textarea").first.fill(calc)
            self.button(page, "确认交卷", "mobile-390")
            self.confirm_modal(page, "确认锁定交卷", "mobile-390", width=390)
            self.button(page, "复制交卷回执", "mobile-390")
            as_receipt = page.evaluate("window.__execCopied.at(-1)")
            parsed_as = mb.restore_backup([as_receipt])
            self.assertEqual(parsed_as["questions"][0]["answer"], calc)

        # 4. Paste load on dashboard without <input type="file">
        with self.demo("dashboard", "mobile-390") as page:
            raw_prog = (UI.parent / "progress-template.json").read_text(encoding="utf-8")
            self.button(page, "粘贴读取", "mobile-390")
            page.locator("#modalInput").fill(raw_prog)
            self.press(page, page.locator("#modal").get_by_role("button", name="读取", exact=True), "mobile-390")
            expect(page.locator("h2")).to_have_text("示例课程（请替换）")
            expect(page.locator("#notice")).to_contain_text("已读取记录")

        # 5. Paste load a 1.3 progress archive with provisional/disputed summary
        with self.demo("dashboard", "mobile-390") as page:
            doc13 = json.loads((UI.parent / "progress-template.json").read_text(encoding="utf-8"))
            doc13["schema_version"] = "1.3"
            doc13["meta"]["course"] = "1.3 兼容测试课"
            doc13["quiz"] = {
                "id": "z13",
                "revision": 1,
                "feedback_mode": "formal",
                "question_order": ["q1"],
                "questions": [{"id": "q1", "type": "short_answer", "prompt": "简答", "points": 2, "topic_ids": ["topic-01-01"]}],
            }
            doc13["attempts"] = [{
                "id": "a1",
                "question_id": "q1",
                "round": 1,
                "status": "submitted",
                "original_answer": "ans",
                "hint_level": 0,
                "answer_revealed": False,
                "score": 2,
                "max_score": 2,
                "grading_basis": "simulated_rubric",
                "eval_source": "model_single",
                "grading_status": "provisional",
                "exposure_phase": "none",
                "submitted_at": "2026-12-26T00:00:00Z",
            }]
            doc13["grading_revisions"] = []
            self.button(page, "粘贴读取", "mobile-390")
            page.locator("#modalInput").fill(json.dumps(doc13, ensure_ascii=False))
            self.press(page, page.locator("#modal").get_by_role("button", name="读取", exact=True), "mobile-390")
            expect(page.locator("h2")).to_have_text("1.3 兼容测试课")
            expect(page.locator("main")).to_contain_text("待核暂评 1 条")


if __name__ == "__main__":
    unittest.main(verbosity=2)
