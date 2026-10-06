"""Read-only comparison of sealed assets; writes only a new ignored receipt."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def inventory():
    paths = [ROOT / "dist" / "archive", ROOT / "dist" / "candidates"]
    records = []
    for directory in paths:
        for path in sorted(directory.rglob("*")):
            if path.is_symlink():
                raise RuntimeError("Sealed asset is a link")
            if path.is_file():
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                records.append({"path": path.relative_to(ROOT).as_posix(), "bytes": path.stat().st_size, "sha256": digest})
    tags = subprocess.check_output(["git", "show-ref", "--tags", "-d"], cwd=ROOT, text=True)
    sealed_roots = ["dist/archive", *[path.relative_to(ROOT).as_posix()
                    for path in (ROOT / "dist/candidates").iterdir() if path.is_dir()]]
    return {"tags": tags, "files": records, "sealed_roots": sealed_roots}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["freeze", "verify"])
    args = parser.parse_args()
    root = ROOT / ".cache" / "btux"
    baseline = root / "protected-baseline.json"
    if args.mode == "freeze" and baseline.exists():
        raise RuntimeError("Baseline already exists; never overwrite it")
    current = inventory()
    if args.mode == "freeze":
        root.mkdir(parents=True, exist_ok=True)
        with baseline.open("x", encoding="utf-8") as stream:
            json.dump(current, stream, indent=2)
        print("Protected baseline recorded:", len(current["files"]), "files")
    else:
        previous = json.loads(baseline.read_text(encoding="utf-8"))
        # New candidates are permitted. Every frozen member and every tag must
        # remain identical; no deletion, replacement or re-compression is allowed.
        by_path = {item["path"]: item for item in current["files"]}
        protected_set = {item["path"] for item in current["files"] if any(
            item["path"].startswith(prefix + "/") for prefix in previous["sealed_roots"])}
        if protected_set != {item["path"] for item in previous["files"]}:
            raise RuntimeError("Protected file set mismatch")
        if previous["tags"] != current["tags"] or any(by_path.get(item["path"]) != item for item in previous["files"]):
            raise RuntimeError("Protected identity mismatch")
        print("Protected tags and", len(previous["files"]), "files MATCH")


if __name__ == "__main__":
    main()
