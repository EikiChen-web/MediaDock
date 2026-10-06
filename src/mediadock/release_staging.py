"""Create a sidecar-tool MediaDock release directory from verified artifacts."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sys
from typing import Any, Sequence
from urllib.parse import urlsplit
from uuid import uuid4


class ReleaseStagingError(RuntimeError):
    """Raised when release inputs cannot produce a complete verified directory."""


@dataclass(frozen=True, slots=True)
class _ToolSpec:
    name: str
    source_relative_path: Path
    release_relative_path: PurePosixPath
    manifest_key: str
    hash_key: str


@dataclass(frozen=True, slots=True)
class _PreparedTool:
    spec: _ToolSpec
    source_path: Path
    version: str
    sha256: str
    license: str
    source: str


_TOOL_SPECS = (
    _ToolSpec("aria2", Path("aria2") / "aria2c.exe",
              PurePosixPath("tools/aria2/aria2c.exe"), "aria2", "aria2"),
    _ToolSpec(
        "yt-dlp",
        Path("yt-dlp") / "yt-dlp.exe",
        PurePosixPath("tools/yt-dlp/yt-dlp.exe"),
        "yt-dlp",
        "yt-dlp",
    ),
    _ToolSpec(
        "ffmpeg",
        Path("ffmpeg") / "ffmpeg.exe",
        PurePosixPath("tools/ffmpeg/ffmpeg.exe"),
        "ffmpeg",
        "ffmpeg",
    ),
    _ToolSpec(
        "ffprobe",
        Path("ffmpeg") / "ffprobe.exe",
        PurePosixPath("tools/ffmpeg/ffprobe.exe"),
        "ffmpeg",
        "ffprobe",
    ),
    _ToolSpec(
        "deno",
        Path("deno") / "deno.exe",
        PurePosixPath("tools/deno/deno.exe"),
        "deno",
        "deno",
    ),
)

ARIA2_NOTICES = ("AUTHORS", "COPYING", "ChangeLog", "LICENSE.OpenSSL", "NEWS", "README.html", "README.mingw")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_source_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ReleaseStagingError(f"Source manifest is missing: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReleaseStagingError(f"Source manifest is invalid: {type(exc).__name__}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("tools"), list):
        raise ReleaseStagingError("Source manifest must contain a tools array")
    return payload


def _tool_records(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for candidate in payload["tools"]:
        if not isinstance(candidate, dict):
            continue
        key = str(candidate.get("key") or candidate.get("name") or "").strip().lower()
        if key:
            records[key] = candidate
    return records


def _required_text(record: dict[str, Any], field: str, tool_name: str) -> str:
    value = str(record.get(field) or "").strip()
    if not value or "\x00" in value:
        raise ReleaseStagingError(f"{tool_name} manifest field is missing: {field}")
    return value


def _safe_source(record: dict[str, Any], tool_name: str) -> str:
    source = str(record.get("source") or record.get("source_url") or "").strip()
    parsed = urlsplit(source)
    if (
        parsed.scheme.lower() != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ReleaseStagingError(f"{tool_name} source must be a public HTTPS URL")
    return source


def _recorded_binary_hash(record: dict[str, Any], spec: _ToolSpec) -> str:
    recorded = record.get("binary_sha256")
    if isinstance(recorded, dict):
        value = str(recorded.get(spec.hash_key) or "").strip().lower()
    else:
        value = str(recorded or "").strip().lower()
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise ReleaseStagingError(f"{spec.name} manifest binary_sha256 is invalid")
    return value


def _prepare_tools(tool_root: Path, source_manifest: Path) -> list[_PreparedTool]:
    records = _tool_records(_load_source_manifest(source_manifest))
    prepared: list[_PreparedTool] = []
    for spec in _TOOL_SPECS:
        source_path = (tool_root / spec.source_relative_path).resolve()
        if not source_path.is_file():
            raise ReleaseStagingError(f"Required tool is missing: {spec.name} ({source_path})")
        record = records.get(spec.manifest_key)
        if record is None:
            raise ReleaseStagingError(f"Source manifest is missing tool metadata: {spec.name}")
        actual_hash = sha256_file(source_path)
        recorded_hash = _recorded_binary_hash(record, spec)
        if actual_hash != recorded_hash:
            raise ReleaseStagingError(f"Source hash mismatch for {spec.name}")
        prepared.append(
            _PreparedTool(
                spec=spec,
                source_path=source_path,
                version=_required_text(record, "version", spec.name),
                sha256=actual_hash,
                license=_required_text(record, "license", spec.name),
                source=_safe_source(record, spec.name),
            )
        )
    return prepared


def _bundled_manifest_entry(tool: _PreparedTool, staged_path: Path) -> dict[str, str]:
    staged_hash = sha256_file(staged_path)
    if staged_hash != tool.sha256:
        raise ReleaseStagingError(f"Staged hash mismatch for {tool.spec.name}")
    return {
        "name": tool.spec.name,
        "version": tool.version,
        "scope": "BUNDLED",
        "relative_path": tool.spec.release_relative_path.as_posix(),
        "sha256": staged_hash,
        "license": tool.license,
        "source": tool.source,
    }


def stage_release(
    *,
    executable: str | Path,
    tool_root: str | Path,
    source_manifest: str | Path,
    release_dir: str | Path,
    bt_component: str | Path | None = None,
) -> Path:
    """Stage one complete release without changing build or system state."""

    executable_path = Path(executable).expanduser().resolve()
    tools_path = Path(tool_root).expanduser().resolve()
    manifest_path = Path(source_manifest).expanduser().resolve()
    output_path = Path(release_dir).expanduser().resolve()
    if not executable_path.is_file():
        raise ReleaseStagingError(f"MediaDock executable is missing: {executable_path}")
    if output_path.exists():
        raise ReleaseStagingError(f"Release directory already exists: {output_path}")

    prepared = _prepare_tools(tools_path, manifest_path)
    component_manifest = None
    if bt_component is not None:
        from .core.bt_component import verify_component
        try:
            component_manifest = verify_component(Path(bt_component))
        except RuntimeError as exc:
            raise ReleaseStagingError(str(exc)) from exc
    for name in ARIA2_NOTICES:
        if not (tools_path / "aria2" / name).is_file():
            raise ReleaseStagingError(f"Required aria2 notice is missing: {name}")
    staging_path = output_path.parent / f".{output_path.name}.staging-{uuid4().hex}"
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        staging_path.mkdir()
        shutil.copy2(executable_path, staging_path / "MediaDock.exe")
        (staging_path / "licenses").mkdir()

        entries: list[dict[str, str]] = []
        for tool in prepared:
            destination = staging_path.joinpath(*tool.spec.release_relative_path.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tool.source_path, destination)
            entries.append(_bundled_manifest_entry(tool, destination))

        for name in ARIA2_NOTICES:
            source = tools_path / "aria2" / name
            destination = staging_path / "tools" / "aria2" / name
            shutil.copy2(source, destination)
            if sha256_file(source) != sha256_file(destination):
                raise ReleaseStagingError(f"Staged aria2 notice hash mismatch: {name}")

        bundled_manifest = {
            "schema_version": 1,
            "scope": "BUNDLED",
            "tools": entries,
        }
        from mediadock.version import APP_VERSION, PACKAGE_VERSION, RELEASE_LABEL, WINDOWS_VERSION
        bundled_manifest["application"] = {"version": APP_VERSION, "package_version": PACKAGE_VERSION,
            "release_label": RELEASE_LABEL, "file_version": WINDOWS_VERSION}
        if component_manifest is not None:
            component_destination = staging_path / "tools" / "bt_host"
            shutil.copytree(Path(bt_component), component_destination)
            if verify_component(component_destination) != component_manifest:
                raise ReleaseStagingError("BT component changed during staging")
            bundled_manifest["components"] = [{"name": "bt_host", "scope": "BUNDLED",
                "version": component_manifest["host_version"], "protocol": component_manifest["protocol"],
                "inventory_path": "tools/bt_host/inventory.json",
                "inventory_sha256": sha256_file(component_destination / "inventory.json")}]
        manifest_destination = staging_path / "tools" / "manifest.json"
        manifest_destination.write_text(
            json.dumps(bundled_manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        staging_path.rename(output_path)
    except ReleaseStagingError:
        if staging_path.exists():
            shutil.rmtree(staging_path, ignore_errors=True)
        raise
    except OSError as exc:
        if staging_path.exists():
            shutil.rmtree(staging_path, ignore_errors=True)
        raise ReleaseStagingError(f"Release staging failed: {type(exc).__name__}: {exc}") from exc
    return output_path


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Stage a MediaDock sidecar-tools release")
    parser.add_argument("--executable", required=True)
    parser.add_argument("--tool-root", required=True)
    parser.add_argument("--source-manifest", required=True)
    parser.add_argument("--release-dir", required=True)
    parser.add_argument("--bt-component")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _argument_parser().parse_args(argv)
    try:
        output = stage_release(
            executable=arguments.executable,
            tool_root=arguments.tool_root,
            source_manifest=arguments.source_manifest,
            release_dir=arguments.release_dir,
            bt_component=arguments.bt_component,
        )
    except ReleaseStagingError as exc:
        print(f"Release staging failed: {exc}", file=sys.stderr)
        return 2
    print(f"Staged MediaDock release: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["ReleaseStagingError", "main", "sha256_file", "stage_release"]
