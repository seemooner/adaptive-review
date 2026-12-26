"""Unit and workflow-contract tests for tools/release.py."""
import io
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import release  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


def _init_sample_repo(base: Path, version: str = "1.2.3") -> tuple[Path, str]:
    repo = base / "repo"
    (repo / "adaptive-review").mkdir(parents=True)
    (repo / "gemini-mobile").mkdir(parents=True)
    (repo / "VERSION").write_text(f"{version}\n", encoding="utf-8", newline="\n")
    (repo / "adaptive-review" / "SKILL.md").write_text(
        f"# 随身学习与备考 · {version}\n", encoding="utf-8", newline="\n"
    )
    (repo / "adaptive-review" / "LICENSE").write_text("MIT\n", encoding="utf-8", newline="\n")
    (repo / "adaptive-review" / "README.md").write_text(
        f"# Adaptive Review {version}\n", encoding="utf-8", newline="\n"
    )
    (repo / "adaptive-review" / "CHANGELOG.md").write_text(
        f"# {version} · 2026-12-23\n\n- Release item A.\n- Release item B.\n\n"
        "# 1.2.2 · 2026-12-22\n\n- Previous item.\n",
        encoding="utf-8",
        newline="\n",
    )
    (repo / "gemini-mobile" / "SKILL.md").write_text(
        f"description: Adaptive Review v{version}\n# Mobile v{version}\n",
        encoding="utf-8",
        newline="\n",
    )
    (repo / "gemini-mobile" / "LICENSE").write_text("MIT\n", encoding="utf-8", newline="\n")
    (repo / "README.md").write_text(
        f"**v{version}**\n"
        f"https://github.com/seemooner/adaptive-review/releases/download/v{version}/adaptive-review-v{version}.zip\n"
        f"https://github.com/seemooner/adaptive-review/releases/download/v{version}/adaptive-review-gemini-mobile-v{version}.zip\n"
        f"https://github.com/seemooner/adaptive-review/releases/download/v{version}/SHA256SUMS.txt\n",
        encoding="utf-8",
        newline="\n",
    )
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    sha = _git(repo, "rev-parse", "HEAD")
    return repo, sha


class _FakeResponse:
    def __init__(self, status: int):
        self.status = status

    def getcode(self) -> int:
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class ReleaseToolTests(unittest.TestCase):
    def test_verify_and_notes_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, sha = _init_sample_repo(Path(tmp), "1.2.3")
            msg = release.verify_release(repo, "v1.2.3", sha, main_ref="main")
            self.assertIn("OK: verified v1.2.3", msg)
            notes_path = Path(tmp) / "notes.md"
            release.write_notes(repo, "v1.2.3", notes_path)
            notes = notes_path.read_text(encoding="utf-8")
            self.assertIn("# 1.2.3 · 2026-12-23", notes)
            self.assertIn("- Release item A.", notes)
            self.assertNotIn("Previous item", notes)
            with self.assertRaises(release.ReleaseError):
                release.write_notes(repo, "v1.2.3", notes_path)

    def test_verify_rejects_bad_inputs_and_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, sha = _init_sample_repo(Path(tmp), "1.2.3")
            with self.assertRaisesRegex(release.ReleaseError, "Invalid tag format"):
                release.verify_release(repo, "1.2.3", sha)
            with self.assertRaisesRegex(release.ReleaseError, "VERSION mismatch"):
                release.verify_release(repo, "v1.2.4", sha)
            with self.assertRaisesRegex(release.ReleaseError, "Invalid target commit"):
                release.verify_release(repo, "v1.2.3", sha[:7])

            # README download link missing
            readme = repo / "README.md"
            orig_readme = readme.read_text(encoding="utf-8")
            readme.write_text("**v1.2.3**\n", encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(release.ReleaseError, "README.md missing"):
                release.verify_release(repo, "v1.2.3", sha)
            readme.write_text(orig_readme, encoding="utf-8", newline="\n")

            # Empty changelog section
            changelog = repo / "adaptive-review" / "CHANGELOG.md"
            orig_changelog = changelog.read_text(encoding="utf-8")
            changelog.write_text("# 1.2.3 · 2026-12-23\n\n# 1.2.2\n- old\n", encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(release.ReleaseError, "no bullet items"):
                release.verify_release(repo, "v1.2.3", sha)
            changelog.write_text(orig_changelog, encoding="utf-8", newline="\n")

            # Missing changelog section
            changelog.write_text("# 1.2.2 · 2026-12-22\n\n- old\n", encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(release.ReleaseError, "missing top-level section"):
                release.verify_release(repo, "v1.2.3", sha)
            changelog.write_text(orig_changelog, encoding="utf-8", newline="\n")

            # Side branch commit not ancestor of main
            _git(repo, "checkout", "-b", "side")
            (repo / "extra.txt").write_text("x\n", encoding="utf-8", newline="\n")
            _git(repo, "add", "extra.txt")
            _git(repo, "commit", "-m", "side")
            side_sha = _git(repo, "rev-parse", "HEAD")
            with self.assertRaisesRegex(release.ReleaseError, "not an ancestor"):
                release.verify_release(repo, "v1.2.3", side_sha, main_ref="main")

            # Existing tag pointing to a different commit
            _git(repo, "tag", "v1.2.3", sha)
            with self.assertRaisesRegex(release.ReleaseError, "already exists and points to"):
                release.verify_release(repo, "v1.2.3", side_sha)

    def test_package_prefixes_checksums_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, sha = _init_sample_repo(Path(tmp), "1.2.3")
            out = Path(tmp) / "dist"
            release.package_release(repo, "v1.2.3", sha, out)
            full_zip = out / "adaptive-review-v1.2.3.zip"
            mobile_zip = out / "adaptive-review-gemini-mobile-v1.2.3.zip"
            sums = out / "SHA256SUMS.txt"
            self.assertTrue(full_zip.is_file() and mobile_zip.is_file() and sums.is_file())
            with zipfile.ZipFile(full_zip) as zf:
                names = zf.namelist()
                self.assertTrue(all(n.startswith("adaptive-review/") for n in names))
                self.assertIn("adaptive-review/SKILL.md", names)
                self.assertIn("adaptive-review/LICENSE", names)
            with zipfile.ZipFile(mobile_zip) as zf:
                names = zf.namelist()
                self.assertTrue(all(n.startswith("adaptive-review-gemini-mobile/") for n in names))
                self.assertIn("adaptive-review-gemini-mobile/SKILL.md", names)
                self.assertIn("adaptive-review-gemini-mobile/LICENSE", names)
            release.verify_checksums(out, sums)
            with self.assertRaisesRegex(release.ReleaseError, "Refusing to overwrite"):
                release.package_release(repo, "v1.2.3", sha, out)

    def test_check_remote_responses(self):
        # An explicit empty token bypasses environment lookup. Clearing all of
        # os.environ loses empty Git config values on Windows for later tests.
        with self.assertRaisesRegex(release.ReleaseError, "Missing GH_TOKEN"):
            release.check_remote_release("seemooner/adaptive-review", "v1.2.3", token="")

        not_found = urllib.error.HTTPError("https://api.github.com", 404, "Not Found", {}, io.BytesIO())
        with mock.patch("urllib.request.urlopen", side_effect=not_found):
            msg = release.check_remote_release("seemooner/adaptive-review", "v1.2.3", token="tok")
            self.assertIn("does not exist yet", msg)

        with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(200)):
            with self.assertRaisesRegex(release.ReleaseError, "already exists"):
                release.check_remote_release("seemooner/adaptive-review", "v1.2.3", token="tok")

        for code in (401, 403, 500):
            err = urllib.error.HTTPError("https://api.github.com", code, f"HTTP {code}", {}, io.BytesIO())
            with mock.patch("urllib.request.urlopen", side_effect=err):
                with self.assertRaisesRegex(release.ReleaseError, f"HTTP {code}"):
                    release.check_remote_release("seemooner/adaptive-review", "v1.2.3", token="tok")

        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaisesRegex(release.ReleaseError, "Network error"):
                release.check_remote_release("seemooner/adaptive-review", "v1.2.3", token="tok")

    def test_packaged_archive_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            good_zip = tmp_path / "good.zip"
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("adaptive-review/SKILL.md", "# Test\n")
                zf.writestr("adaptive-review/LICENSE", "MIT\n")
                zf.writestr(
                    "adaptive-review/tests/test_ok.py",
                    "import unittest\n"
                    "class Ok(unittest.TestCase):\n"
                    "    def test_ok(self):\n"
                    "        self.assertTrue(True)\n",
                )
                zf.writestr("adaptive-review/scripts/validate_progress.py", "print('OK')\n")
                zf.writestr("adaptive-review/assets/progress-template.json", "{}\n")
            msg = release.test_packaged_archive(zip_path=good_zip)
            self.assertIn("passed isolated tests", msg)

            bad_zip = tmp_path / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("adaptive-review/SKILL.md", "# Test\n")
                zf.writestr("adaptive-review/LICENSE", "MIT\n")
                zf.writestr(
                    "adaptive-review/tests/test_escape.py",
                    "from pathlib import Path\n"
                    "import unittest\n"
                    "class Escape(unittest.TestCase):\n"
                    "    def test_escape(self):\n"
                    "        (Path(__file__).resolve().parents[1].parent / 'tools' / 'examples.json').read_text(encoding='utf-8')\n",
                )
                zf.writestr("adaptive-review/scripts/validate_progress.py", "print('OK')\n")
                zf.writestr("adaptive-review/assets/progress-template.json", "{}\n")
            with self.assertRaisesRegex(release.ReleaseError, "Isolated package check failed"):
                release.test_packaged_archive(zip_path=bad_zip)

    def test_workflow_contracts(self):
        ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("concurrency:", ci_text)
        self.assertIn("release.py test-package", ci_text)
        self.assertNotIn("contents: write", ci_text)
        self.assertNotIn("\n  release:", ci_text)
        self.assertNotIn("gh release", ci_text)

        rel_text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("concurrency:", rel_text)
        self.assertIn("cancel-in-progress: false", rel_text)
        self.assertIn("workflow_dispatch:", rel_text)
        self.assertIn("tags:", rel_text)
        self.assertIn("release.py test-package", rel_text)
        self.assertIn("git fetch --tags --force origin", rel_text)
        self.assertNotIn("git fetch --tags origin", rel_text)
        self.assertNotIn("pull_request", rel_text)
        self.assertNotIn("branches:", rel_text)

        self.assertTrue((ROOT / "adaptive-review" / "assets" / "ui" / "template.html").is_file())
        self.assertEqual(list((ROOT / "adaptive-review").rglob("*.in")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
