"""BT task identities and managed paths. No native or Qt imports."""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import unicodedata
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from .bt_errors import BtInputError as ValueError
from .bt_seeding import task_seeding_policy, validate_seeding_policy

ENGINE = "libtorrent_bt"
MAX_METADATA = 2 * 1024 * 1024
MAX_FILES = 10000
MAX_PATH = 220
MAX_NATIVE_PATH = 1024  # UTF-16 units; fixed native Windows long-path support.

LAYOUT_LEGACY = "exclusive"
LAYOUT_NATURAL = "natural"
CONTROL_CONTAINER = ".mediadock-bt"


def is_bt_task(task):
    return "bt" in (task.get("raw_options") or {})


def hashes(value):
    if not isinstance(value, dict) or not value or set(value) - {"v1", "v2"}:
        raise ValueError("BT 内容身份无效")
    result = {}
    for kind, digest in value.items():
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{%d}" % (40 if kind == "v1" else 64), digest):
            raise ValueError("BT 内容身份无效")
        result[kind] = digest
    return result


def overlaps(left, right):
    return any(right.get(kind) == value for kind, value in hashes(left).items())


def assert_unique(identities, tasks, task_id=""):
    for task in tasks:
        if task.get("id") != task_id and is_bt_task(task):
            if overlaps(identities, task["raw_options"]["bt"]["hashes"]):
                raise ValueError("相同 BT 内容已存在，请使用已有任务")


def safe_relative(value):
    if not isinstance(value, str) or len(value) > MAX_PATH:
        raise ValueError("BT 文件路径过长或无效")
    if "\\" in value or ntpath.splitdrive(value)[0] or value.startswith("/"):
        raise ValueError("BT 文件路径必须是安全相对路径")
    parts = value.split("/")
    for part in parts:
        if (not part or len(part.encode("utf-16-le")) // 2 > 255
                or part in {".", ".."} or part[-1] in " ."
                or re.search(r'[<>:"\\|?*\x00-\x1f\x7f]', part)
                or re.match(r"(?i)^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", part)
                or part.casefold().startswith(".mediadock")):
            raise ValueError("BT 文件含不安全的 Windows 路径")
    return value


def validate_files(files):
    if not isinstance(files, list) or not 0 < len(files) <= MAX_FILES:
        raise ValueError("BT 文件数量无效或超限")
    seen = set()
    for index, entry in enumerate(files):
        if entry.get("index") != index or type(entry.get("size")) is not int or entry["size"] < 0:
            raise ValueError("BT 文件清单无效")
        path = safe_relative(entry.get("path"))
        key = unicodedata.normalize("NFC", path).casefold()
        if key in seen:
            raise ValueError("BT 文件路径冲突")
        seen.add(key)
        if entry.get("symlink"):
            raise ValueError("不支持 BT 符号链接")
    for path in seen:
        parts = path.split("/")
        if any("/".join(parts[:i]) in seen for i in range(1, len(parts))):
            raise ValueError("BT 文件与目录路径冲突")
    return files


def priorities(files, selected):
    validate_files(files)
    if not isinstance(selected, list) or len(selected) != len(files) or any(type(v) is not int or v not in {0, 4, 7} for v in selected):
        raise ValueError("BT 文件优先级无效")
    if any(v and f.get("pad") for f, v in zip(files, selected)):
        raise ValueError("不能选择 pad 文件")
    if not sum(f["size"] for f, v in zip(files, selected) if v):
        raise ValueError("请选择至少一个非空文件")
    return selected


def filesystem_path(path):
    """Use Windows extended paths for I/O, keeping ordinary task identities."""
    path = Path(path).absolute()
    if os.name == "nt" and not str(path).startswith("\\\\"):
        return Path("\\\\?\\" + str(path))
    return path


def no_reparse(path):
    path = Path(path).absolute()
    for entry in [path, *path.parents]:
        candidate = filesystem_path(entry)
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("BT 不支持链接或 reparse 路径")
    return path


def local_directory(path):
    if not isinstance(path, (str, Path)) or not str(path).strip() or "\x00" in str(path):
        raise ValueError("BT 目标必须是本机已有目录")
    if str(path).startswith("\\\\"):
        raise ValueError("BT 目标必须是本机已有目录")
    path = no_reparse(path)
    probe = filesystem_path(path)
    if not probe.is_dir() or str(path).startswith("\\\\"):
        raise ValueError("BT 目标必须是本机已有目录")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) != 3:
            raise ValueError("BT 原型只支持本机固定驱动器")
    return path


def validate_targets(root, files):
    root = Path(root).absolute()
    for entry in validate_files(files):
        target = no_reparse(root / entry["path"])
        if (len(str(target).encode("utf-16-le")) // 2 > MAX_NATIVE_PATH
                or not target.is_relative_to(root)):
            raise ValueError("BT 目标路径超限")


def normalize_windows_path_key(path):
    """Canonicalize an absolute path using Windows case-folding and Unicode NFC."""
    raw = str(path).removeprefix("\\\\?\\")
    normalized = ntpath.normpath(os.path.abspath(raw))
    drive, tail = ntpath.splitdrive(normalized)
    parts = [unicodedata.normalize("NFC", part).casefold() for part in tail.split("\\") if part]
    drive_key = unicodedata.normalize("NFC", drive).casefold()
    if not parts:
        return drive_key + "\\"
    return drive_key + "\\" + "\\".join(parts)


def _paths_overlap(left_key, right_key):
    if left_key == right_key:
        return True
    left_prefix = left_key if left_key.endswith("\\") else left_key + "\\"
    right_prefix = right_key if right_key.endswith("\\") else right_key + "\\"
    return left_key.startswith(right_prefix) or right_key.startswith(left_prefix)


def classify_bt_layout(files):
    """Classify non-pad torrent entries into single_file, multi_file_dir, or multi_root."""
    validated = validate_files(files)
    real = [entry for entry in validated if not entry.get("pad")]
    if not real:
        raise ValueError("BT 文件清单无效")
    if len(real) == 1 and "/" not in real[0]["path"]:
        return {
            "resource_kind": "single_file",
            "top_entries": [real[0]["path"]],
            "natural_supported": True,
        }
    if all("/" in entry["path"] for entry in real):
        exact_tops = {entry["path"].split("/", 1)[0] for entry in real}
        folded_tops = {unicodedata.normalize("NFC", top).casefold() for top in exact_tops}
        if len(exact_tops) == 1 and len(folded_tops) == 1:
            return {
                "resource_kind": "multi_file_dir",
                "top_entries": [next(iter(exact_tops))],
                "natural_supported": True,
            }
    seen_folded = {}
    ordered_tops = []
    for entry in real:
        top = entry["path"].split("/", 1)[0]
        key = unicodedata.normalize("NFC", top).casefold()
        if key not in seen_folded:
            seen_folded[key] = top
            ordered_tops.append(top)
    return {
        "resource_kind": "multi_root",
        "top_entries": ordered_tops,
        "natural_supported": False,
    }


def targets_digest(files):
    validated = validate_files(files)
    paths = sorted(entry["path"] for entry in validated if not entry.get("pad"))
    payload = json.dumps(paths, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def bt_layout_schema(bt):
    schema = bt.get("layout_schema", 1)
    if type(schema) is not int or schema not in {1, 2}:
        raise ValueError("不支持的 BT 目录布局版本")
    return schema


def bt_layout_mode(bt):
    schema = bt_layout_schema(bt)
    mode = bt.get("layout_mode", LAYOUT_LEGACY if schema == 1 else LAYOUT_NATURAL)
    if (schema == 1 and mode != LAYOUT_LEGACY) or (schema == 2 and mode != LAYOUT_NATURAL):
        raise ValueError("BT 目录布局模式与版本不匹配")
    return mode


def bt_native_save_path(bt):
    if bt_layout_schema(bt) == 2:
        value = bt.get("save_path", "")
        if not isinstance(value, str) or not value:
            raise ValueError("BT 原生保存目录无效")
        return value
    return bt["root"]


def bt_part_file_dir(bt, task_id):
    if bt_layout_schema(bt) == 1:
        return ""
    expected = f"{CONTROL_CONTAINER}/{task_id}"
    actual = bt.get("part_file_dir")
    if actual != expected:
        raise ValueError("BT 控制目录标识不匹配")
    return expected


def bt_display_path(bt):
    if bt_layout_schema(bt) == 2:
        return str(bt.get("display_path") or bt.get("root") or bt.get("save_path") or "")
    return str(bt.get("root") or "")


def bt_open_directory(bt):
    if bt_layout_schema(bt) == 2:
        if bt.get("resource_kind") == "multi_file_dir":
            candidate = str(bt.get("display_path") or "")
            if candidate and filesystem_path(candidate).is_dir():
                return candidate
        return str(bt.get("save_path") or bt.get("display_path") or "")
    return str(bt.get("root") or "")


def bt_owned_target_keys(bt):
    """Return normalized Windows path keys owned by a BT task."""
    schema = bt_layout_schema(bt)
    if schema == 1:
        root = bt.get("root")
        return [normalize_windows_path_key(root)] if root else []
    save_path = Path(bt["save_path"]).absolute()
    keys = [normalize_windows_path_key(save_path / top) for top in bt.get("top_entries", [])]
    if bt.get("part_file_dir"):
        keys.append(normalize_windows_path_key(save_path / bt["part_file_dir"]))
    return keys


def assert_bt_targets_available(candidate_task, existing_tasks):
    """Reject cross-task target overlaps across pending/paused/active/completed tasks."""
    if not is_bt_task(candidate_task):
        return
    bt = candidate_task["raw_options"]["bt"]
    if bt_layout_schema(bt) != 2:
        return
    task_id = str(candidate_task.get("id") or "")
    candidate_keys = bt_owned_target_keys(bt)
    for other in existing_tasks:
        if str(other.get("id") or "") == task_id:
            continue
        other_options = other.get("raw_options") or {}
        if "bt" in other_options:
            other_keys = bt_owned_target_keys(other_options["bt"])
        elif "file_transfer" in other_options:
            target = other_options["file_transfer"].get("target")
            other_keys = [normalize_windows_path_key(target)] if target else []
        else:
            continue
        for left in candidate_keys:
            for right in other_keys:
                if _paths_overlap(left, right):
                    raise ValueError("目标路径与已有任务冲突；不会覆盖或共用目录，请更换目录或勾选独立任务目录")


def preview_bt_target(parent, files, *, exclusive=False):
    """Compute human-readable destination path and fallback note without touching disk."""
    validate_files(files)
    layout = classify_bt_layout(files)
    parent_text = str(parent or "").strip()
    if exclusive:
        return {
            "layout_mode": LAYOUT_LEGACY,
            "resource_kind": layout["resource_kind"],
            "fallback": False,
            "display_path": str(Path(parent_text) / "MediaDock-BT-<任务ID>") if parent_text else "",
            "note": "已选择独立任务目录：将在目标目录下创建隔离任务子目录。",
        }
    if not layout["natural_supported"]:
        return {
            "layout_mode": LAYOUT_LEGACY,
            "resource_kind": "multi_root",
            "fallback": True,
            "display_path": str(Path(parent_text) / "MediaDock-BT-<任务ID>") if parent_text else "",
            "note": "检测到多根目录种子，为避免散落文件，将自动使用独立任务目录。",
        }
    top = layout["top_entries"][0]
    display = str(Path(parent_text) / top) if parent_text else top
    kind_note = (
        "单文件自然路径：直接保存至选定目录。"
        if layout["resource_kind"] == "single_file"
        else "多文件自然路径：按种子原始目录创建，不嵌套额外 UUID 目录。"
    )
    return {
        "layout_mode": LAYOUT_NATURAL,
        "resource_kind": layout["resource_kind"],
        "fallback": False,
        "display_path": display,
        "note": kind_note,
    }


def _hide_directory(path):
    if os.name != "nt":
        return
    import ctypes
    probe = str(filesystem_path(path))
    attrs = ctypes.windll.kernel32.GetFileAttributesW(probe)
    if attrs != -1 and not (attrs & 0x02):
        ctypes.windll.kernel32.SetFileAttributesW(probe, attrs | 0x02)


def _cleanup_empty_control_reservation(ctrl_base, ctrl_dir, marker, dir_identity, marker_identity, created_base):
    try:
        no_reparse(ctrl_dir)
        current = filesystem_path(ctrl_dir).lstat()
        if (current.st_dev, current.st_ino) == (dir_identity.st_dev, dir_identity.st_ino):
            children = list(filesystem_path(ctrl_dir).iterdir())
            if children == [filesystem_path(marker)] and marker_identity is not None:
                no_reparse(marker)
                current_marker = filesystem_path(marker).lstat()
                if (current_marker.st_dev, current_marker.st_ino) == (marker_identity.st_dev, marker_identity.st_ino):
                    filesystem_path(marker).unlink()
                    children = list(filesystem_path(ctrl_dir).iterdir())
            if not children:
                filesystem_path(ctrl_dir).rmdir()
        if created_base:
            no_reparse(ctrl_base)
            if not list(filesystem_path(ctrl_base).iterdir()):
                filesystem_path(ctrl_base).rmdir()
    except (OSError, ValueError):
        pass


def reserve_natural_storage(parent, task_id, identities, files, existing_tasks=()):
    """Reserve versioned natural layout ownership without creating payload dirs."""
    parent = local_directory(parent)
    layout = classify_bt_layout(files)
    if not layout["natural_supported"]:
        raise ValueError("此种子包含多个根目录条目，请使用独立任务目录")
    validate_targets(parent, files)
    top = layout["top_entries"][0]
    display_path = str(parent / top)
    digest = targets_digest(files)
    target_count = sum(1 for entry in files if not entry.get("pad"))
    candidate = {
        "id": task_id,
        "raw_options": {
            "bt": {
                "layout_schema": 2,
                "layout_mode": LAYOUT_NATURAL,
                "save_path": str(parent),
                "display_path": display_path,
                "part_file_dir": f"{CONTROL_CONTAINER}/{task_id}",
                "top_entries": list(layout["top_entries"]),
                "files": files,
            }
        },
    }
    assert_bt_targets_available(candidate, existing_tasks)

    top_fold = unicodedata.normalize("NFC", top).casefold()
    with os.scandir(filesystem_path(parent)) as entries:
        for existing in entries:
            if unicodedata.normalize("NFC", existing.name).casefold() == top_fold:
                raise ValueError("目标路径已存在同名文件或目录，不会覆盖或认领已有内容；请更换目录或勾选独立任务目录")
    try:
        filesystem_path(parent / top).lstat()
    except FileNotFoundError:
        pass
    else:
        raise ValueError("目标路径已存在同名文件或目录，不会覆盖或认领已有内容；请更换目录或勾选独立任务目录")

    ctrl_base = parent / CONTROL_CONTAINER
    no_reparse(ctrl_base)
    if filesystem_path(ctrl_base).exists() and not filesystem_path(ctrl_base).is_dir():
        raise ValueError("BT 控制目录状态异常，请更换保存目录")
    ctrl_dir = ctrl_base / task_id
    if (len(str(ctrl_dir).encode("utf-16-le")) // 2) > MAX_NATIVE_PATH - 80:
        raise ValueError("请选择更短的 BT 保存目录")
    no_reparse(ctrl_dir)

    created_base = False
    if not filesystem_path(ctrl_base).exists():
        filesystem_path(ctrl_base).mkdir()
        created_base = True
    _hide_directory(ctrl_base)
    filesystem_path(ctrl_dir).mkdir(exist_ok=False)
    marker = ctrl_dir / ".mediadock-owner.json"
    dir_identity = filesystem_path(ctrl_dir).lstat()
    marker_identity = None
    record = {
        "schema": 2,
        "layout_mode": LAYOUT_NATURAL,
        "task": task_id,
        "hashes": hashes(identities),
        "save_path": str(parent),
        "display_path": display_path,
        "resource_kind": layout["resource_kind"],
        "top_entries": list(layout["top_entries"]),
        "target_count": target_count,
        "targets_sha256": digest,
    }
    try:
        with Path(filesystem_path(marker) if len(str(marker)) >= 240 else marker).open("x", encoding="utf-8") as stream:
            marker_identity = os.fstat(stream.fileno())
            json.dump(record, stream, ensure_ascii=False)
    except Exception:
        _cleanup_empty_control_reservation(ctrl_base, ctrl_dir, marker, dir_identity, marker_identity, created_base)
        raise
    return {
        "layout_schema": 2,
        "layout_mode": LAYOUT_NATURAL,
        "save_path": str(parent),
        "display_path": display_path,
        "open_directory": display_path if layout["resource_kind"] == "multi_file_dir" else str(parent),
        "part_file_dir": f"{CONTROL_CONTAINER}/{task_id}",
        "resource_kind": layout["resource_kind"],
        "top_entries": list(layout["top_entries"]),
        "targets_sha256": digest,
        "root": display_path,
    }


def reserve_root(parent, task_id, identities, files=None):
    parent = local_directory(parent)
    root = parent / ("MediaDock-BT-" + task_id)
    if len(str(root)) > 150:
        raise ValueError("请选择更短的 BT 保存目录")
    if files is not None:
        validate_targets(root, files)
    root.mkdir()
    marker = root / ".mediadock-owner.json"
    directory_identity = root.lstat()
    marker_identity = None
    try:
        with marker.open("x", encoding="utf-8") as stream:
            marker_identity = os.fstat(stream.fileno())
            json.dump({"schema": 1, "task": task_id, "hashes": hashes(identities)}, stream)
    except Exception:
        # Only remove our own newly created, unchanged, empty directory/file.
        # No recursive operation, and no cleanup of a historical reservation.
        try:
            no_reparse(root)
            current = root.lstat()
            if (current.st_dev, current.st_ino) == (directory_identity.st_dev, directory_identity.st_ino):
                children = list(root.iterdir())
                if children == [marker] and marker_identity is not None:
                    no_reparse(marker)
                    current_marker = marker.lstat()
                    if (current_marker.st_dev, current_marker.st_ino) == (marker_identity.st_dev, marker_identity.st_ino):
                        marker.unlink()
                        children = list(root.iterdir())
                if not children:
                    root.rmdir()
        except (OSError, ValueError):
            pass  # Keep unexpected content/identity; never remove it for cleanup.
        raise
    return str(root)


def verify_root(root, task_id, identities, files):
    root = local_directory(root)
    marker = root / ".mediadock-owner.json"
    no_reparse(marker)
    record = json.loads(marker.read_text(encoding="utf-8"))
    if record != {"schema": 1, "task": task_id, "hashes": hashes(identities)}:
        raise ValueError("BT 目录所有权不匹配")
    validate_targets(root, files)
    # Check unexpected reparse points too, including partfile and empty folders.
    for base, dirs, names in os.walk(filesystem_path(root), followlinks=False):
        for name in dirs + names:
            no_reparse(Path(base) / name)
    return root


def verify_bt_storage(bt, task_id, identities, files):
    """Verify either legacy exclusive (schema 1) or natural (schema 2) BT storage."""
    schema = bt_layout_schema(bt)
    bt_layout_mode(bt)
    if schema == 1:
        return verify_root(bt["root"], task_id, identities, files)

    save_path = local_directory(bt.get("save_path", ""))
    part_dir = bt_part_file_dir(bt, task_id)
    layout = classify_bt_layout(files)
    if (not layout["natural_supported"]
            or bt.get("resource_kind") != layout["resource_kind"]
            or bt.get("top_entries") != layout["top_entries"]):
        raise ValueError("BT 自然目录清单合同不匹配")
    expected_display = str(save_path / layout["top_entries"][0])
    if normalize_windows_path_key(bt.get("display_path", "")) != normalize_windows_path_key(expected_display):
        raise ValueError("BT 显示路径与目标合同不匹配")
    digest = targets_digest(files)
    if bt.get("targets_sha256") != digest:
        raise ValueError("BT 文件清单摘要不匹配")

    ctrl_dir = save_path / part_dir
    no_reparse(ctrl_dir)
    if not filesystem_path(ctrl_dir).is_dir():
        raise ValueError("BT 任务控制目录缺失")
    marker = ctrl_dir / ".mediadock-owner.json"
    no_reparse(marker)
    try:
        record = json.loads(filesystem_path(marker).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("BT 目录所有权记录损坏或不可读") from None
    expected_record = {
        "schema": 2,
        "layout_mode": LAYOUT_NATURAL,
        "task": task_id,
        "hashes": hashes(identities),
        "save_path": str(save_path),
        "display_path": str(bt["display_path"]),
        "resource_kind": layout["resource_kind"],
        "top_entries": list(layout["top_entries"]),
        "target_count": sum(1 for entry in files if not entry.get("pad")),
        "targets_sha256": digest,
    }
    if not isinstance(record, dict) or record.keys() != expected_record.keys():
        raise ValueError("BT 目录所有权不匹配")
    for key in ("schema", "layout_mode", "task", "hashes", "resource_kind", "top_entries", "target_count", "targets_sha256"):
        if record.get(key) != expected_record[key]:
            raise ValueError("BT 目录所有权不匹配")
    for path_key in ("save_path", "display_path"):
        if normalize_windows_path_key(record.get(path_key, "")) != normalize_windows_path_key(expected_record[path_key]):
            raise ValueError("BT 目录所有权不匹配")

    for base, dirs, names in os.walk(filesystem_path(ctrl_dir), followlinks=False):
        for name in dirs + names:
            no_reparse(Path(base) / name)

    validate_targets(save_path, files)
    top_path = save_path / layout["top_entries"][0]
    try:
        info = filesystem_path(top_path).lstat()
    except FileNotFoundError:
        info = None
    if info is not None:
        no_reparse(top_path)
        if layout["resource_kind"] == "single_file" and stat.S_ISDIR(info.st_mode):
            raise ValueError("BT 目标文件与已有目录冲突")
        if layout["resource_kind"] == "multi_file_dir":
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("BT 目标目录与已有文件冲突")
            for base, dirs, names in os.walk(filesystem_path(top_path), followlinks=False):
                for name in dirs + names:
                    no_reparse(Path(base) / name)
    return save_path


def discard_empty_reservation(task):
    """Undo only this fresh task's empty owned reservation; never delete payload."""
    bt = task["raw_options"]["bt"]
    if bt_layout_schema(bt) == 2:
        save_path = local_directory(bt["save_path"])
        ctrl_base = save_path / CONTROL_CONTAINER
        ctrl_dir = save_path / bt_part_file_dir(bt, task["id"])
        marker = ctrl_dir / ".mediadock-owner.json"
        no_reparse(marker)
        record = json.loads(filesystem_path(marker).read_text(encoding="utf-8"))
        if (not isinstance(record, dict) or record.get("schema") != 2
                or record.get("task") != task["id"]
                or record.get("hashes") != hashes(bt["hashes"])
                or record.get("targets_sha256") != targets_digest(bt["files"])):
            raise ValueError("BT 目录所有权不匹配")
        for top in bt.get("top_entries", []):
            try:
                filesystem_path(save_path / top).lstat()
                return False
            except FileNotFoundError:
                pass
        if list(filesystem_path(ctrl_dir).iterdir()) != [filesystem_path(marker)]:
            return False
        filesystem_path(marker).unlink()
        try:
            filesystem_path(ctrl_dir).rmdir()
        except OSError:
            no_reparse(ctrl_dir)
            with Path(filesystem_path(marker) if len(str(marker)) >= 240 else marker).open("x", encoding="utf-8") as stream:
                json.dump(record, stream, ensure_ascii=False)
            raise
        try:
            no_reparse(ctrl_base)
            if not list(filesystem_path(ctrl_base).iterdir()):
                filesystem_path(ctrl_base).rmdir()
        except (OSError, ValueError):
            pass
        return True

    root = local_directory(bt["root"])
    marker = root / ".mediadock-owner.json"
    no_reparse(marker)
    expected = {"schema": 1, "task": task["id"], "hashes": hashes(bt["hashes"])}
    if json.loads(marker.read_text(encoding="utf-8")) != expected:
        raise ValueError("BT 目录所有权不匹配")
    if list(root.iterdir()) != [marker]:
        return False
    marker.unlink()
    try:
        root.rmdir()  # Nonrecursive; an unexpected new file prevents removal.
    except OSError:
        # Preserve ownership if a concurrent file prevents empty-root removal.
        no_reparse(root)
        with marker.open("x", encoding="utf-8") as stream:
            json.dump(expected, stream)
        raise
    return True


def validate_network(mode, magnet="", trackers=()):
    if mode not in {"loopback", "direct"}:
        raise ValueError("BT 代理尚未实现；请选择本机演示或明确直连")
    peers = []
    if magnet:
        if len(magnet) > 16384 or not magnet.startswith("magnet:?"):
            raise ValueError("无效磁力链接")
        fields = parse_qsl(urlsplit(magnet).query, keep_blank_values=True)
        if any(k not in {"xt", "dn", "tr", "x.pe"} for k, _ in fields):
            raise ValueError("不支持磁力链接的外部获取字段")
        trackers = [*trackers, *(v for k, v in fields if k == "tr")]
        for key, value in fields:
            if key == "x.pe":
                host, sep, port = value.rpartition(":")
                if not sep or host != "127.0.0.1" or not port.isdecimal() or not 0 < int(port) < 65536:
                    raise ValueError("原型只接受明确的本机 peer")
                peers.append([host, int(port)])
    for value in trackers:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https", "udp"} or not parsed.hostname:
            raise ValueError("Tracker 地址无效")
        if mode == "loopback" and parsed.hostname != "127.0.0.1":
            raise ValueError("本机演示禁止非本机 tracker")
    return peers


def make_bt_task(metadata, parent, selected, mode, down_limit=0, up_limit=0, *,
                 layout_mode=None, seeding_policy=None, existing_tasks=None):
    from .bt_network import default_profile, validate_profile
    identities = hashes(metadata["hashes"])
    files = validate_files(metadata["files"])
    selected = priorities(files, selected)
    profile = validate_profile(metadata.get("profile", default_profile()))
    if profile["mode"] != mode:
        raise ValueError("BT 元数据与网络 profile 不匹配；请重新读取")
    if any(type(n) is not int or not 0 <= n <= 1024**3 for n in (down_limit, up_limit)):
        raise ValueError("BT 限速无效（0 表示不限速）")
    requested_layout = layout_mode if layout_mode is not None else metadata.get("layout_mode", LAYOUT_LEGACY)
    if requested_layout not in {LAYOUT_LEGACY, LAYOUT_NATURAL}:
        raise ValueError("不支持的 BT 目录布局模式")
    layout_info = classify_bt_layout(files)
    fallback_reason = ""
    effective_layout = requested_layout
    if effective_layout == LAYOUT_NATURAL and not layout_info["natural_supported"]:
        effective_layout = LAYOUT_LEGACY
        fallback_reason = "multi_root"
    policy_source = seeding_policy if seeding_policy is not None else metadata.get("seeding_policy")
    effective_seeding = (
        validate_seeding_policy(policy_source)
        if policy_source is not None
        else task_seeding_policy(metadata)
    )
    existing = existing_tasks if existing_tasks is not None else metadata.get("existing_tasks", ())

    task_id = str(uuid4())
    # Validate all metadata before reserving storage.
    bt = {"schema": 1, "engine": ENGINE, "task_id": task_id, "hashes": identities,
          "files": files, "priorities": selected, "root": "", "network": mode,
          "peers": metadata.get("peers", []), "metadata_key": metadata["metadata_key"],
          "download_limit": down_limit, "upload_limit": up_limit, "share": False,
          "phase": "queued", "attempt": 0, "resume_generation": 0,
          "uploaded": 0, "selected_complete": False,
          "seeding_policy": effective_seeding,
          "seeding_elapsed": 0, "seeding_remaining": None,
          "manual_share": False, "stopping_seeding": False}
    bt.update(profile=profile, private=bool(metadata.get("private", False)), network_history=[])
    bt["creation_profile"] = dict(profile)
    from .bt_trackers import initial
    bt["trackers"] = initial(metadata.get("trackers", []))
    if metadata.get("tracker_config"):
        from .bt_trackers import configuration
        bt["trackers"] = configuration({"trackers": metadata["tracker_config"]})
    if metadata.get("original_source"):
        bt["import_source"] = metadata["original_source"]
    if metadata.get("global_trackers_snapshot"):
        from copy import deepcopy
        bt["global_trackers_snapshot"] = deepcopy(metadata["global_trackers_snapshot"])

    if effective_layout == LAYOUT_NATURAL:
        reserved = reserve_natural_storage(parent, task_id, identities, files, existing_tasks=existing)
        bt.update(reserved)
        output_path = reserved["display_path"]
    else:
        root = reserve_root(parent, task_id, identities, files)
        bt.update(layout_schema=1, layout_mode=LAYOUT_LEGACY, root=root)
        if fallback_reason:
            bt["layout_fallback_reason"] = fallback_reason
        output_path = root

    task = {"id": task_id, "url": "bt:" + next(iter(identities.values())), "site": "bt",
            "title": metadata["name"], "output_path": output_path, "status": "pending",
            "total_bytes": sum(f["size"] for f, v in zip(files, selected) if v),
            "proxy_mode": "direct", "cookie_mode": "none", "raw_options": {"bt": bt}}
    try:
        verify_bt_storage(bt, task_id, identities, files)
    except Exception:
        discard_empty_reservation(task)
        raise
    return task
