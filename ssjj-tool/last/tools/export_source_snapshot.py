"""Copy the current working source tree into last/ for independent review.

This copies uncommitted source edits too. Generated binaries, caches and local
account data are intentionally left out. The manifest records exact hashes.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "last"
SKIP_DIRS = {
    ".git", ".pytest_cache", "__pycache__", "_local", "_trash", "last",
    "versions", "risk_payload", "bin", "obj", "captures", "build",
    "dist", "release", "_analysis", "_backups", "_shots", "_snapshots",
    "_bundle_test", "_extract_backup", "static_backup", "static_mods",
    "lobby_res_cache", "risk_ca", ".tmp",
}
SKIP_SUFFIXES = {
    ".dll", ".exe", ".lib", ".obj", ".sys", ".spec", ".zip",
    ".log", ".dmp", ".pyc", ".pid", ".swf",
}
SKIP_NAMES = {"payload_dll.h", "quick_login.json", "toolbox_settings.json",
              "risk_config.json", "upstream.json"}


def _git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                            text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def source_files() -> list[Path]:
    files: list[Path] = []
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            path = Path(folder) / name
            if name in SKIP_NAMES or path.suffix.lower() in SKIP_SUFFIXES:
                continue
            if path.is_symlink() or not path.is_file():
                continue
            files.append(path.relative_to(ROOT))
    return sorted(files)


def export() -> dict:
    if ROOT.name.lower() == "last":
        raise RuntimeError("run the exporter from the parent source repository")
    if DEST.resolve().parent != ROOT.resolve():
        raise RuntimeError("snapshot target is outside the source workspace")
    DEST.mkdir(exist_ok=True)
    entries = []
    for relative in source_files():
        source = ROOT / relative
        target = DEST / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        payload = source.read_bytes()
        entries.append({"path": relative.as_posix(), "bytes": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest()})
    manifest = {
        "format": 1,
        "source_commit": _git("rev-parse", "HEAD"),
        "working_tree_modified": bool(_git("status", "--porcelain", "--untracked-files=no")),
        "file_count": len(entries),
        "files": entries,
    }
    (DEST / "SNAPSHOT_MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    result = export()
    print("Copied %d source files to %s" % (result["file_count"], DEST))
