"""Verify the exact upstream trees before consuming code or instructions."""
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "institutional/upstream-lock.json"


def git(path, *args):
    return subprocess.check_output(
        ["git", "-C", str(path), *args], text=True, stderr=subprocess.PIPE
    ).strip()


def verify_sources(root=ROOT):
    root = Path(root).resolve()
    lock = json.loads((root / "institutional/upstream-lock.json").read_text())
    output = {}
    for source in lock["sources"]:
        path = root / source["path"]
        if not path.is_dir() or path.is_symlink():
            raise RuntimeError(f"Missing upstream checkout: {source['name']}")
        if Path(git(path, "rev-parse", "--show-toplevel")).resolve() != path:
            raise RuntimeError("Not a distinct upstream worktree")
        if git(path, "rev-parse", "HEAD") != source["commit"]:
            raise RuntimeError(f"Wrong commit: {source['name']}")
        if git(path, "rev-parse", "HEAD^{tree}") != source["tree"]:
            raise RuntimeError("Tree mismatch")
        if git(path, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"):
            raise RuntimeError(f"Dirty upstream checkout: {source['name']}")
        if hashlib.sha256((path / source["license_file"]).read_bytes()).hexdigest() != source["license_sha256"]:
            raise RuntimeError("License text mismatch")
        output[source["name"]] = source["commit"]
    return output


def tutor_skill(root=ROOT):
    """Return trusted, pinned text for explicit teaching sessions only."""
    verify_sources(root)
    return (Path(root) / "vendor/agent_skills/socratic-tutor/SKILL.md").read_text()
