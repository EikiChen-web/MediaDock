"""R18 natural BT layout, versioned ownership, collisions, rollback, and legacy compat tests."""
from __future__ import annotations

from copy import deepcopy
import ctypes
import json
import os
from pathlib import Path
import subprocess
import unicodedata

import pytest
from PySide6.QtCore import QObject, QPointF, QUrl
from PySide6.QtQml import QQmlApplicationEngine

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_errors import BtInputError
from mediadock.core.bt_transfer import (
    CONTROL_CONTAINER,
    LAYOUT_LEGACY,
    LAYOUT_NATURAL,
    assert_bt_targets_available,
    bt_display_path,
    bt_layout_mode,
    bt_layout_schema,
    bt_native_save_path,
    bt_open_directory,
    bt_part_file_dir,
    discard_empty_reservation,
    make_bt_task,
    normalize_windows_path_key,
    preview_bt_target,
    verify_bt_storage,
)
from mediadock.core.file_transfer import make_file_task
from mediadock.services.database import Database
from mediadock.services.workspace_coordinator import DownloadCoordinator
from test_aria2_ui import ROOT, backend as ui_backend, qapp  # noqa: F401


def _meta(name="SamplePack", files=None, hash_char="a"):
    if files is None:
        files = [
            {"index": 0, "path": f"{name}/video.mkv", "size": 200},
            {"index": 1, "path": f"{name}/sub/track.ass", "size": 50},
        ]
    return {
        "name": name,
        "hashes": {"v1": hash_char * 40},
        "files": files,
        "metadata_key": hash_char * 64,
        "trackers": [],
        "peers": [],
        "private": False,
    }


def test_natural_multifile_and_single_file_contracts(tmp_path):
    dl = tmp_path / "Video"
    dl.mkdir()
    sibling = dl / "already_here.txt"
    sibling.write_text("do not touch", encoding="utf-8")

    # 1. Multi-file single root -> save_path=dl, display_path=dl/SamplePack, part_file_dir=.mediadock-bt/<id>
    multi = make_bt_task(_meta("SamplePack"), str(dl), [4, 4], "loopback", layout_mode=LAYOUT_NATURAL)
    bt_m = multi["raw_options"]["bt"]
    assert bt_layout_schema(bt_m) == 2
    assert bt_layout_mode(bt_m) == LAYOUT_NATURAL
    assert bt_native_save_path(bt_m) == str(dl)
    assert bt_display_path(bt_m) == str(dl / "SamplePack")
    assert Path(bt_m["save_path"]) == dl
    assert bt_part_file_dir(bt_m, multi["id"]) == f"{CONTROL_CONTAINER}/{multi['id']}"
    assert "MediaDock-BT-" not in bt_m["display_path"]
    assert not (dl / "SamplePack").exists()  # Host/libtorrent creates payload dir cleanly on start.
    ctrl = dl / CONTROL_CONTAINER / multi["id"]
    assert (ctrl / ".mediadock-owner.json").is_file()
    if os.name == "nt":
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(dl / CONTROL_CONTAINER))
        assert attrs & 0x02

    # When multi_file_dir does not exist yet on disk, open dir returns save_path; once dir exists, opens ResourceDir.
    assert bt_open_directory(bt_m) == str(dl)
    (dl / "SamplePack").mkdir()
    assert bt_open_directory(bt_m) == str(dl / "SamplePack")
    verify_bt_storage(bt_m, multi["id"], bt_m["hashes"], bt_m["files"])

    # 2. Single-file torrent -> save_path=dl, display_path=dl/movie.mp4, bt_open_directory=dl
    single_meta = _meta("movie.mp4", [{"index": 0, "path": "movie.mp4", "size": 512}], hash_char="b")
    single = make_bt_task(single_meta, str(dl), [4], "loopback", layout_mode=LAYOUT_NATURAL)
    bt_s = single["raw_options"]["bt"]
    assert bt_m["id"] if False else True
    assert bt_layout_schema(bt_s) == 2
    assert bt_native_save_path(bt_s) == str(dl)
    assert bt_display_path(bt_s) == str(dl / "movie.mp4")
    assert bt_open_directory(bt_s) == str(dl)
    verify_bt_storage(bt_s, single["id"], bt_s["hashes"], bt_s["files"])

    # Sibling user content untouched!
    assert sibling.read_text(encoding="utf-8") == "do not touch"


def test_multi_root_fallback_and_explicit_exclusive_mode(tmp_path):
    dl = tmp_path / "dl"
    dl.mkdir()
    multi_root_files = [
        {"index": 0, "path": "a/one.bin", "size": 10},
        {"index": 1, "path": "b/two.bin", "size": 20},
    ]
    preview_nat = preview_bt_target(str(dl), multi_root_files, exclusive=False)
    assert preview_nat["fallback"] is True
    assert preview_nat["layout_mode"] == LAYOUT_LEGACY

    task = make_bt_task(_meta("MultiRoot", multi_root_files, hash_char="c"), str(dl), [4, 4], "loopback", layout_mode=LAYOUT_NATURAL)
    bt = task["raw_options"]["bt"]
    assert bt_layout_schema(bt) == 1
    assert bt_layout_mode(bt) == LAYOUT_LEGACY
    assert bt["layout_fallback_reason"] == "multi_root"
    assert Path(bt["root"]).name == f"MediaDock-BT-{task['id']}"
    assert bt_part_file_dir(bt, task["id"]) == ""

    # User explicitly selects exclusive UUID layout even for single-root torrent.
    excl = make_bt_task(_meta("SingleRoot", hash_char="d"), str(dl), [4, 0], "loopback", layout_mode=LAYOUT_LEGACY)
    bt_e = excl["raw_options"]["bt"]
    assert bt_layout_schema(bt_e) == 1
    assert bt_layout_mode(bt_e) == LAYOUT_LEGACY
    assert Path(bt_e["root"]).name == f"MediaDock-BT-{excl['id']}"


def test_natural_layout_rejects_disk_and_cross_task_collisions(tmp_path):
    dl = tmp_path / "Shared"
    dl.mkdir()

    # 1. Existing disk directory with different case (Windows casefold collision) + Unicode NFD vs NFC.
    (dl / "existing_dir").mkdir()
    with pytest.raises(BtInputError):
        make_bt_task(
            _meta("Existing_Dir", [{"index": 0, "path": "Existing_Dir/file.bin", "size": 10}], hash_char="e"),
            str(dl),
            [4],
            "loopback",
            layout_mode=LAYOUT_NATURAL,
        )

    nfd_name = unicodedata.normalize("NFD", "Café")
    nfc_name = unicodedata.normalize("NFC", "Café")
    (dl / nfd_name).write_bytes(b"existing-user-content")
    assert normalize_windows_path_key(dl / nfd_name) == normalize_windows_path_key(dl / nfc_name)
    with pytest.raises(BtInputError):
        make_bt_task(
            _meta(nfc_name, [{"index": 0, "path": nfc_name, "size": 20}], hash_char="f"),
            str(dl),
            [4],
            "loopback",
            layout_mode=LAYOUT_NATURAL,
        )
    assert (dl / nfd_name).read_bytes() == b"existing-user-content"

    # 2. Cross-task collision: queued/paused/completed BT vs another BT AND HTTP file task vs BT natural!
    coord = DownloadCoordinator(Database(tmp_path / "mediadock.db"))
    first = make_bt_task(
        _meta("CollideDir", [{"index": 0, "path": "CollideDir/a.bin", "size": 10}], hash_char="1"),
        str(dl),
        [4],
        "loopback",
        layout_mode=LAYOUT_NATURAL,
    )
    coord.enqueue(first, start=False)

    with pytest.raises(BtInputError):
        make_bt_task(
            _meta("collidedir", [{"index": 0, "path": "collidedir/b.bin", "size": 10}], hash_char="2"),
            str(dl),
            [4],
            "loopback",
            layout_mode=LAYOUT_NATURAL,
            existing_tasks=coord.tasks,
        )

    http_task = make_file_task("https://example.com/clip.mp4", str(dl), "clip.mp4")
    coord.enqueue(http_task, start=False)
    bt_same_file = make_bt_task(
        _meta("CLIP.MP4", [{"index": 0, "path": "CLIP.MP4", "size": 10}], hash_char="3"),
        str(dl),
        [4],
        "loopback",
        layout_mode=LAYOUT_NATURAL,
    )
    with pytest.raises(BtInputError):
        coord.enqueue(bt_same_file, start=False)
    discard_empty_reservation(bt_same_file)

    # 3. Path traversal / reserved Windows names / invalid schema
    with pytest.raises(BtInputError):
        make_bt_task(_meta("CON", [{"index": 0, "path": "CON/file.bin", "size": 10}], hash_char="4"), str(dl), [4], "loopback", layout_mode=LAYOUT_NATURAL)
    with pytest.raises(BtInputError):
        make_bt_task(_meta("Esc", [{"index": 0, "path": "../escape.bin", "size": 10}], hash_char="5"), str(dl), [4], "loopback", layout_mode=LAYOUT_NATURAL)
    with pytest.raises(BtInputError):
        bt_layout_schema({"layout_schema": 99})


def test_rollback_and_scoped_verification_preserve_siblings_and_reject_reparse(tmp_path):
    dl = tmp_path / "dl"
    dl.mkdir()
    keep = dl / "keep.bin"
    keep.write_bytes(b"user-data")
    task = make_bt_task(_meta("CleanPack", hash_char="6"), str(dl), [4, 4], "loopback", layout_mode=LAYOUT_NATURAL)
    assert discard_empty_reservation(task) is True
    assert not (dl / CONTROL_CONTAINER).exists()
    assert keep.read_bytes() == b"user-data"

    # Legacy schema-1 task compatibility
    legacy = make_bt_task(_meta("OldPack", hash_char="7"), str(dl), [4, 0], "loopback", layout_mode=LAYOUT_LEGACY)
    bt_old = legacy["raw_options"]["bt"]
    assert bt_layout_schema(bt_old) == 1
    assert bt_old["layout_mode"] == LAYOUT_LEGACY
    verify_bt_storage(bt_old, legacy["id"], bt_old["hashes"], bt_old["files"])

    # Reparse junction in target directory is rejected by verify_bt_storage
    if os.name == "nt":
        target_outside = tmp_path / "outside"
        target_outside.mkdir()
        task2 = make_bt_task(_meta("JunctionPack", hash_char="8"), str(dl), [4, 4], "loopback", layout_mode=LAYOUT_NATURAL)
        junction = dl / "JunctionPack"
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target_outside)], capture_output=True, text=True)
        if proc.returncode == 0:
            with pytest.raises(BtInputError):
                verify_bt_storage(task2["raw_options"]["bt"], task2["id"], task2["raw_options"]["bt"]["hashes"], task2["raw_options"]["bt"]["files"])
            junction.rmdir()


def test_qml_bt_import_pane_layout_preview_and_visibility(ui_backend, qapp, tmp_path):
    dl = tmp_path / "dl"
    dl.mkdir()
    controller = ui_backend.btController
    controller.preview = {
        **_meta("PreviewMovie", [{"index": 0, "path": "PreviewMovie/main.mkv", "size": 100}], hash_char="9"),
        "profile": controller.networkProfile,
        "network": controller.network,
    }
    controller.files.reset(controller.preview["files"])

    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": ui_backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        assert engine.rootObjects()
        window = engine.rootObjects()[0]
        import_win = window.findChild(QObject, "btImportWindow")
        assert import_win is not None
        import_win.open()
        import_win.setProperty("width", 680)
        import_win.setProperty("height", 450)
        qapp.processEvents()

        dir_field = import_win.findChild(QObject, "btDirectory")
        toggle = import_win.findChild(QObject, "btExclusiveLayout")
        preview = import_win.findChild(QObject, "btTargetPreview")
        start_btn = import_win.findChild(QObject, "btStart")
        assert dir_field and toggle and preview and start_btn

        dir_field.setProperty("text", str(dl))
        qapp.processEvents()
        assert toggle.property("checked") is False
        assert "PreviewMovie" in preview.property("text")
        assert "MediaDock-BT-" not in preview.property("text")

        toggle.setProperty("checked", True)
        qapp.processEvents()
        assert "MediaDock-BT-" in preview.property("text")
        bottom = start_btn.mapToScene(QPointF(0, start_btn.height())).y()
        assert bottom <= import_win.height()
    finally:
        dispose_qml_engine(engine)
