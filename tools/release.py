"""Explicit release validation, remote checks, changelog extraction, and packaging."""
import argparse
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

TAG_RE = re.compile(r"^v(\d+\.\d+\.\d+)$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REPO_RE = re.compile(r"^[^/\s]+/[^/\s]+$")
ASSETS_FULL_PREFIX = "adaptive-review/"
ASSETS_MOBILE_PREFIX = "adaptive-review-gemini-mobile/"


class ReleaseError(RuntimeError):
    """Raised when a release gate or operation fails closed."""


def parse_tag(tag: str) -> str:
    match = TAG_RE.match(tag)
    if not match:
        raise ReleaseError(f"Invalid tag format '{tag}'; expected vX.Y.Z")
    return match.group(1)


def parse_sha(sha: str) -> str:
    if not SHA_RE.match(sha):
        raise ReleaseError(f"Invalid target commit '{sha}'; expected 40-char lowercase hex SHA")
    return sha


def run_git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise ReleaseError(f"git {' '.join(args)} failed: {detail}")
    return proc


def resolve_commit(repo: Path, sha: str) -> str:
    parse_sha(sha)
    resolved = run_git(repo, "rev-parse", "--verify", f"{sha}^{{commit}}").stdout.strip()
    if resolved != sha:
        raise ReleaseError(f"Target commit mismatch: requested {sha}, resolved {resolved}")
    return resolved


def extract_changelog(text: str, version: str) -> str:
    heading_re = re.compile(rf"^# {re.escape(version)}(?:\s|·|$)")
    lines = text.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if heading_re.match(line):
            start = idx
            break
    if start is None:
        raise ReleaseError(f"CHANGELOG.md is missing top-level section for {version}")
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        if lines[idx].startswith("# "):
            end = idx
            break
    section = lines[start:end]
    body_lines = section[1:]
    if not any(line.strip().startswith("- ") and len(line.strip()) > 2 for line in body_lines):
        raise ReleaseError(f"CHANGELOG.md section for {version} has no bullet items")
    while section and not section[-1].strip():
        section.pop()
    return "\n".join(section) + "\n"


def _read_text(path: Path) -> str:
    if not path.is_file():
        raise ReleaseError(f"Required file missing: {path}")
    return path.read_text(encoding="utf-8")


def verify_release(repo: Path, tag: str, target: str, main_ref: str | None = None) -> str:
    version = parse_tag(tag)
    resolved = resolve_commit(repo, target)

    if main_ref:
        anc = run_git(repo, "merge-base", "--is-ancestor", resolved, main_ref, check=False)
        if anc.returncode != 0:
            raise ReleaseError(f"Target commit {resolved} is not an ancestor of {main_ref}")

    tag_exists = run_git(repo, "show-ref", "--verify", "--quiet", f"refs/tags/{tag}", check=False)
    if tag_exists.returncode == 0:
        tag_commit = run_git(repo, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}").stdout.strip()
        if tag_commit != resolved:
            raise ReleaseError(
                f"Tag {tag} already exists and points to {tag_commit}, not target {resolved}"
            )
    elif tag_exists.returncode != 1:
        detail = (tag_exists.stderr or tag_exists.stdout).strip()
        raise ReleaseError(f"Failed to check tag {tag}: {detail}")

    repo_version = _read_text(repo / "VERSION").strip()
    if repo_version != version:
        raise ReleaseError(f"VERSION mismatch: VERSION={repo_version!r}, tag={tag!r}")

    full_skill = _read_text(repo / "adaptive-review" / "SKILL.md")
    marker = "# 随身学习与备考 · "
    if marker not in full_skill:
        raise ReleaseError("adaptive-review/SKILL.md missing version heading marker")
    skill_version = full_skill.split(marker, 1)[1].splitlines()[0].strip()
    if skill_version != version:
        raise ReleaseError(
            f"adaptive-review/SKILL.md version mismatch: {skill_version!r} != {version!r}"
        )

    mobile_skill = _read_text(repo / "gemini-mobile" / "SKILL.md")
    if mobile_skill.count(f"v{version}") < 2:
        raise ReleaseError(f"gemini-mobile/SKILL.md must mention v{version} in description and heading")

    full_readme = _read_text(repo / "adaptive-review" / "README.md")
    if f"Adaptive Review {version}" not in full_readme:
        raise ReleaseError(f"adaptive-review/README.md missing 'Adaptive Review {version}'")

    root_readme = _read_text(repo / "README.md")
    required_root_markers = (
        f"**v{version}**",
        f"releases/download/v{version}/adaptive-review-v{version}.zip",
        f"releases/download/v{version}/adaptive-review-gemini-mobile-v{version}.zip",
        f"releases/download/v{version}/SHA256SUMS.txt",
    )
    for item in required_root_markers:
        if item not in root_readme:
            raise ReleaseError(f"README.md missing required marker: {item}")

    changelog = _read_text(repo / "adaptive-review" / "CHANGELOG.md")
    extract_changelog(changelog, version)
    return f"OK: verified {tag} at {resolved}"


def write_notes(repo: Path, tag: str, out_path: Path) -> str:
    version = parse_tag(tag)
    changelog = _read_text(repo / "adaptive-review" / "CHANGELOG.md")
    notes = extract_changelog(changelog, version)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        raise ReleaseError(f"Refusing to overwrite existing notes file: {out_path}")
    with out_path.open("x", encoding="utf-8", newline="\n") as fh:
        fh.write(notes)
    return f"OK: wrote release notes to {out_path}"


def _verify_zip(path: Path, prefix: str, required_members: tuple[str, ...]) -> None:
    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()
    if not names:
        raise ReleaseError(f"Archive is empty: {path}")
    bad = [
        name for name in names
        if not name.startswith(prefix)
        or PurePosixPath(name).is_absolute()
        or ".." in PurePosixPath(name).parts
    ]
    if bad:
        raise ReleaseError(f"Archive {path} has entries outside {prefix}: {bad[:3]}")
    missing = [member for member in required_members if member not in names]
    if missing:
        raise ReleaseError(f"Archive {path} missing required entries: {missing}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_checksums(out_dir: Path, sums_path: Path) -> None:
    lines = _read_text(sums_path).splitlines()
    if not lines:
        raise ReleaseError(f"Empty checksum file: {sums_path}")
    for line in lines:
        parts = line.split("  ", 1)
        if len(parts) != 2:
            raise ReleaseError(f"Malformed checksum line: {line!r}")
        expected, name = parts
        target = out_dir / name
        if not target.is_file():
            raise ReleaseError(f"Checksum target missing: {target}")
        actual = _sha256_file(target)
        if actual != expected:
            raise ReleaseError(f"Checksum mismatch for {name}: expected {expected}, got {actual}")


def package_release(repo: Path, tag: str, target: str, out_dir: Path) -> str:
    parse_tag(tag)
    resolved = resolve_commit(repo, target)
    out_dir.mkdir(parents=True, exist_ok=True)
    full_zip = out_dir / f"adaptive-review-{tag}.zip"
    mobile_zip = out_dir / f"adaptive-review-gemini-mobile-{tag}.zip"
    sums_path = out_dir / "SHA256SUMS.txt"

    for artifact in (full_zip, mobile_zip, sums_path):
        if artifact.exists():
            raise ReleaseError(f"Refusing to overwrite existing artifact: {artifact}")

    run_git(repo, "archive", "--format=zip", "-o", str(full_zip), resolved, "adaptive-review")
    run_git(
        repo,
        "archive",
        "--format=zip",
        f"--prefix={ASSETS_MOBILE_PREFIX}",
        "-o",
        str(mobile_zip),
        f"{resolved}:gemini-mobile",
    )

    _verify_zip(
        full_zip,
        ASSETS_FULL_PREFIX,
        (f"{ASSETS_FULL_PREFIX}SKILL.md", f"{ASSETS_FULL_PREFIX}LICENSE"),
    )
    _verify_zip(
        mobile_zip,
        ASSETS_MOBILE_PREFIX,
        (f"{ASSETS_MOBILE_PREFIX}SKILL.md", f"{ASSETS_MOBILE_PREFIX}LICENSE"),
    )

    artifacts = sorted((full_zip, mobile_zip), key=lambda p: p.name)
    checksum_lines = [f"{_sha256_file(p)}  {p.name}\n" for p in artifacts]
    with sums_path.open("x", encoding="utf-8", newline="\n") as fh:
        fh.writelines(checksum_lines)
    verify_checksums(out_dir, sums_path)
    return f"OK: packaged {tag} in {out_dir}"


def test_packaged_archive(
    zip_path: Path | None = None,
    repo: Path | None = None,
    target: str = "HEAD",
) -> str:
    with tempfile.TemporaryDirectory() as build_tmp, tempfile.TemporaryDirectory() as extract_tmp:
        if zip_path is not None:
            active_zip = zip_path
            if not active_zip.is_file():
                raise ReleaseError(f"Package archive missing: {active_zip}")
        else:
            if repo is None:
                raise ReleaseError("Either zip_path or repo must be provided")
            resolved = run_git(repo, "rev-parse", "--verify", f"{target}^{{commit}}").stdout.strip()
            active_zip = Path(build_tmp) / "adaptive-review-test.zip"
            run_git(
                repo,
                "archive",
                "--format=zip",
                "-o",
                str(active_zip),
                resolved,
                "adaptive-review",
            )

        _verify_zip(
            active_zip,
            ASSETS_FULL_PREFIX,
            (f"{ASSETS_FULL_PREFIX}SKILL.md", f"{ASSETS_FULL_PREFIX}LICENSE"),
        )

        extract_dir = Path(extract_tmp)
        with zipfile.ZipFile(active_zip, "r") as zf:
            zf.extractall(extract_dir)

        extracted_pkg = extract_dir / "adaptive-review"
        if not extracted_pkg.is_dir():
            raise ReleaseError(f"Extracted package directory missing: {extracted_pkg}")

        checks = (
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            [sys.executable, "scripts/validate_progress.py", "assets/progress-template.json"],
        )
        for cmd in checks:
            proc = subprocess.run(
                cmd,
                cwd=str(extracted_pkg),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode != 0:
                combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                tail = combined[-2000:]
                raise ReleaseError(
                    f"Isolated package check failed ({' '.join(cmd)}):\n{tail}"
                )

        return f"OK: packaged archive {active_zip.name} passed isolated tests"


def check_remote_release(repo_slug: str, tag: str, token: str | None = None) -> str:
    if not REPO_RE.match(repo_slug):
        raise ReleaseError(f"Invalid repository slug '{repo_slug}'; expected owner/name")
    parse_tag(tag)
    resolved_token = (token if token is not None else (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "")).strip()
    if not resolved_token:
        raise ReleaseError("Missing GH_TOKEN or GITHUB_TOKEN; refusing to guess remote release state")

    url = f"https://api.github.com/repos/{repo_slug}/releases/tags/{tag}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {resolved_token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "adaptive-review-release",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            status = getattr(resp, "status", resp.getcode())
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return f"OK: remote release {tag} does not exist yet"
        raise ReleaseError(f"GitHub API HTTP {exc.code} checking release {tag}: {exc.reason}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ReleaseError(f"Network error checking release {tag}: {exc}") from exc

    if status == 200:
        raise ReleaseError(f"Release {tag} already exists; refusing to overwrite")
    raise ReleaseError(f"Unexpected HTTP {status} checking release {tag}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Adaptive Review release gate tool")
    sub = parser.add_subparsers(dest="command", required=True)

    p_verify = sub.add_parser("verify", help="Verify tag, commit, version alignment, and changelog")
    p_verify.add_argument("--tag", required=True)
    p_verify.add_argument("--target", required=True)
    p_verify.add_argument("--main-ref", default=None)
    p_verify.add_argument("--repo", default=".")

    p_notes = sub.add_parser("notes", help="Extract changelog section for release notes")
    p_notes.add_argument("--tag", required=True)
    p_notes.add_argument("--out", required=True)
    p_notes.add_argument("--repo", default=".")

    p_pkg = sub.add_parser("package", help="Build both ZIP archives and SHA256SUMS.txt")
    p_pkg.add_argument("--tag", required=True)
    p_pkg.add_argument("--target", required=True)
    p_pkg.add_argument("--out", required=True)
    p_pkg.add_argument("--repo", default=".")

    p_remote = sub.add_parser("check-remote", help="Ensure remote GitHub release does not exist")
    p_remote.add_argument("--repo", required=True)
    p_remote.add_argument("--tag", required=True)

    p_test_pkg = sub.add_parser(
        "test-package",
        help="Extract full package into a clean temp dir and run unit tests",
    )
    p_test_pkg.add_argument("--zip", dest="zip_path", default=None)
    p_test_pkg.add_argument("--target", default="HEAD")
    p_test_pkg.add_argument("--repo", default=".")

    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "verify":
            print(verify_release(Path(args.repo).resolve(), args.tag, args.target, args.main_ref or None))
        elif args.command == "notes":
            print(write_notes(Path(args.repo).resolve(), args.tag, Path(args.out)))
        elif args.command == "package":
            print(package_release(Path(args.repo).resolve(), args.tag, args.target, Path(args.out)))
        elif args.command == "check-remote":
            print(check_remote_release(args.repo, args.tag))
        elif args.command == "test-package":
            zip_arg = Path(args.zip_path).resolve() if args.zip_path else None
            print(
                test_packaged_archive(
                    zip_path=zip_arg,
                    repo=Path(args.repo).resolve(),
                    target=args.target,
                )
            )
    except ReleaseError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
