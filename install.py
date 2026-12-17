"""Install the verified skill in Codex or a host-specified skills directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

BASE = Path(__file__).resolve().parent
NAME = "ahui-product-text-repair"
LEGACY = "ahui-product-repair"
FILES = ("SKILL.md", "agents/openai.yaml", "assets/preview/template.html",
         "references/prompt.md", "scripts/patch.py")


def linked(path):
    return path.is_symlink() or (path.exists() and
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def payload(host):
    manifest = json.loads((BASE / "manifest.json").read_text(encoding="utf-8"))
    paths = [NAME + "/" + f for f in FILES] + ["install.py", "INSTALL.md", "HOST-ADAPTER.md"]
    if manifest["skill"] != NAME or set(manifest["sha256"]) != set(paths):
        raise ValueError("Unexpected package file list")
    data = {}
    for path in paths:
        data[path] = (BASE / path).read_bytes()
        if hashlib.sha256(data[path]).hexdigest() != manifest["sha256"][path]:
            raise ValueError("Checksum mismatch: " + path)
    files = {f: data[NAME + "/" + f] for f in FILES}
    if host == "other":
        files["SKILL.md"] += b"\n\n" + data["HOST-ADAPTER.md"]
    return files, manifest["source_utc"]


def matches(folder, files):
    return all((folder / f).is_file() and (folder / f).read_bytes() == content
               for f, content in files.items())


def check_identity(folder):
    entry = folder / "SKILL.md"
    if linked(folder) or linked(entry) or not entry.is_file():
        raise ValueError(f"Check the existing skill directory: {folder}")
    parts = entry.read_text(encoding="utf-8-sig").split("---", 2)
    names = re.findall(r"^name:\s*(.+?)\s*$", parts[1], re.M) if len(parts) == 3 else []
    if parts[0].strip() or len(names) != 1 or names[0].strip("'\"") != folder.name:
        raise ValueError(f"Different skill identity: {folder}")
    if folder.name == LEGACY and "阿辉的产品修复" not in parts[1] + parts[2]:
        raise ValueError(f"Unrecognized legacy skill: {folder}")


def install(roots, files, release):
    current, old = [], []
    for root in roots:
        for name, found in ((NAME, current), (LEGACY, old)):
            folder = root / name
            if folder.is_relative_to(BASE) or BASE.is_relative_to(folder):
                raise ValueError("Extract outside the installation directory")
            if folder.exists() or folder.is_symlink():
                check_identity(folder)
                found.append(folder)
    target = current[0] if current else (old[0].parent if old else roots[0]) / NAME
    if len(current) > 1:
        raise ValueError("Multiple installed copies. Select the active root with --skills-dir.")
    root = target.parent
    stamp = root / ("." + NAME + ".release.json")
    same = bool(current) and matches(target, files)
    if current and stamp.is_file():
        recorded = json.loads(stamp.read_text(encoding="utf-8"))
        if recorded["source_utc"] > release:
            print("Skipped newer:", target)
            return
    if same and not old:
        print("Already current:", target)
        return
    root.mkdir(parents=True, exist_ok=True)
    backups = []
    with tempfile.TemporaryDirectory(prefix=".ahui-install-", dir=root) as tmp:
        stage = Path(tmp) / NAME
        if not same:
            for f, content in files.items():
                path = stage / f
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            if not matches(stage, files):
                raise OSError("Installation staging failed verification")
            marker = Path(tmp) / "release.json"
            marker.write_text(json.dumps({"source_utc": release}), encoding="utf-8")
        installed = False
        try:
            for previous in old + ([] if same else current):
                # Keep backups outside skill discovery, including any local additions.
                backup = Path(tempfile.mkdtemp(prefix=".ahui-backup-", dir=previous.parent.parent)) / previous.name
                previous.rename(backup)
                backups.append((previous, backup))
            if not same:
                stage.rename(target)
                installed = True
                if not matches(target, files):
                    raise OSError("Installed files failed verification")
                marker.replace(stamp)
        except BaseException:
            if installed:
                target.rename(stage)
            for previous, backup in reversed(backups):
                backup.rename(previous)
            raise
    for _, backup in backups:
        print("Backup:", backup)
    print("Updated:" if backups else "Installed:", target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=["codex", "other"], default="codex")
    parser.add_argument("--skills-dir", type=Path, help="Parent directory for the host's skills")
    args = parser.parse_args()
    if args.skills_dir:
        roots = [args.skills_dir]
    elif args.host == "other":
        parser.error("Specify the active skills directory with --skills-dir")
    else:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        roots = [home / "skills", Path.home() / ".agents" / "skills"]
    roots = list(dict.fromkeys(root.expanduser().resolve() for root in roots))
    install(roots, *payload(args.host))


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("Python 3.11+ required")
    main()
