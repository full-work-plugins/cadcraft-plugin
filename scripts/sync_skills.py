#!/usr/bin/env python3
"""Copy and pin independently maintained CADCraft skills."""

import argparse
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("cadcraft-use", "cadcraft-cli", "cadcraft-mcp")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare source, lock, and plugin copy")
    parser.add_argument("source", type=Path, help="root of cadcraft-skills repository")
    args = parser.parse_args()
    source = args.source.resolve()
    status = subprocess.run(["git", "-C", str(source), "status", "--porcelain"], capture_output=True, text=True, check=False)
    if status.returncode or status.stdout.strip():
        raise ValueError("independent skill source must be a clean Git checkout")
    revision = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    if revision.returncode:
        raise ValueError("independent skill source has no Git commit")
    manifest = json.loads((source / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    expected = [f"./skills/{name}" for name in SKILLS]
    if not isinstance(manifest.get("skills"), list) or not set(expected) <= set(manifest["skills"]):
        raise ValueError("skill source manifest differs from the supported skill set")
    def snapshot(commit):
        # 仅从指定提交读取受控文件，不带入工作区缓存或未跟踪资料。
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("invalid skills revision")
        records = subprocess.check_output(["git", "-C", str(source), "ls-tree", "-rz", commit, "--",
                                           *["skills/" + name for name in SKILLS]])
        files = {}
        for record in records.split(b"\0"):
            if not record:
                continue
            entry, path = record.decode().split("\t", 1)
            mode, kind, oid = entry.split()
            parts = Path(path).parts
            if (mode not in ("100644", "100755") or kind != "blob" or len(parts) < 3
                    or parts[0] != "skills" or parts[1] not in SKILLS or ".." in parts):
                raise ValueError("unexpected skill entry: " + path)
            files[path] = (subprocess.check_output(["git", "-C", str(source), "cat-file", "blob", oid]), mode)
        return files

    def identity(files, version, commit):
        hashes = {path: hashlib.sha256(data).hexdigest() for path, (data, _) in files.items()}
        entries = {name: hashes["skills/" + name + "/SKILL.md"] for name in SKILLS}
        return {"source": "full-aigc-skills/cadcraft-skills", "source_version": version,
                "source_commit": commit, "skills_sha256": entries, "files_sha256": hashes}

    lock_path = ROOT / "skills.lock.json"
    if args.check:
        pinned = json.loads(lock_path.read_text(encoding="utf-8"))
        commit = pinned["source_commit"]
        files = snapshot(commit)
        pinned_manifest = json.loads(subprocess.check_output(
            ["git", "-C", str(source), "show", commit + ":.claude-plugin/plugin.json"]))
        if pinned != identity(files, pinned_manifest["version"], commit):
            raise ValueError("source lock identity/version mismatch")
    else:
        commit = revision.stdout.strip()
        files = snapshot(commit)
        lock = identity(files, manifest["version"], commit)
    for path, (contents, mode) in files.items():
        target = ROOT / path
        if target.is_symlink() or target.resolve() != target:
            raise ValueError("unsafe destination: " + path)
        if args.check:
            if not target.is_file() or target.read_bytes() != contents:
                raise ValueError("plugin skill differs from pinned source: " + path)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
            target.chmod(0o755 if mode == "100755" else 0o644)
    if not args.check:
        lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("CADCraft skills synchronized" if not args.check else "CADCraft skills match pinned source")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"cadcraft-plugin: {exc}", file=sys.stderr)
        sys.exit(1)
