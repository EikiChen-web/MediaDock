"""Independent type defaults, tree identity and rate-policy boundaries."""
from copy import deepcopy
from pathlib import Path
import json

import pytest
from PySide6.QtCore import QObject, QPointF, QUrl, Qt
from PySide6.QtQml import QQmlApplicationEngine

from mediadock.app import dispose_qml_engine
from mediadock.core.command_builder import CommandBuilder
from mediadock.core.rate_policy import adopt_global_rates
from mediadock.models.settings import AppSettings, rate_limit
from mediadock.services.settings_service import SettingsService
from mediadock.ui.bt_file_model import BtFileModel
from test_aria2_ui import backend, qapp, ROOT
from test_bt_tracker_selection_qml import click, settle


@pytest.mark.parametrize("nested", [False, True])
def test_directory_migration_priority_and_idempotence(tmp_path, nested):
    path = tmp_path / "settings.json"
    payload = {"general": {"download_directory": r"D:\shared"}} if nested else {"download_directory": r"D:\shared"}
    payload.update(video_downloads={"download_directory": r"E:\video"}, file_downloads={"download_directory": r"F:\file"},
                   transfers={"bt": {"directory": r"H:\bt", "download_limit": 2048}}, future={"keep": True})
    path.write_text(json.dumps(payload), encoding="utf-8")
    original = path.read_bytes()
    service = SettingsService(path)
    model = service.load_model()
    assert [model.directory_for(k) for k in ("video", "file", "bt")] == [r"E:\video", r"F:\file", r"H:\bt"]
    assert model.limit_for("bt") == 2048 and path.read_bytes() == original
    service.save_model(model)
    first = path.read_bytes()
    service = SettingsService(path); service.save_model(service.load_model())
    assert path.read_bytes() == first and service.get("future.keep") is True
    assert list(tmp_path.iterdir()) == [path]


def test_missing_types_inherit_exact_shared_and_custom_factory(tmp_path):
    service = SettingsService(tmp_path / "settings.json", defaults={"download_directory": r"D:\owned"})
    assert {service.load_model().directory_for(k) for k in ("video", "file", "bt")} == {r"D:\owned"}
    service.save(); assert SettingsService(service.path).load_model().transfers == service.load_model().transfers


@pytest.mark.parametrize("value", [True, -1, 1073741825, "2048", 1.5])
def test_rates_reject_invalid(value):
    with pytest.raises(ValueError): rate_limit(value)


def test_old_task_rates_keep_identity_and_resume_history():
    original = {"task_id": "stable", "root": r"D:\actual", "priorities": [4, 0], "resume": "checkpoint",
                "download_limit": 2048, "upload_limit": 1024, "trackers": {"revision": 3}}
    adopted = adopt_global_rates(original, "bt")
    assert original["download_limit"] == 2048 and adopted["download_limit"] == adopted["upload_limit"] == 0
    assert adopted["rate_policy"]["historical_requested"] == {"download_limit": 2048, "upload_limit": 1024}
    for key in ("task_id", "root", "priorities", "resume", "trackers"): assert adopted[key] == original[key]
    assert adopt_global_rates(adopted, "bt") == adopted


@pytest.mark.parametrize("legacy", [["--limit-rate", "8K"], ["--rate-limit", "8K"], ["-r", "8K"],
                                   ["--limit-rate=8K"], ["--rate-limit=8K"], ["-r8K"]])
def test_video_default_removes_legacy_rate_and_omits_unlimited(legacy):
    settings = AppSettings(); settings.advanced.custom_yt_dlp_args = legacy.copy()
    for cap in (32768, 0):
        settings.transfers = {"video": {"directory": r"D:\video", "download_limit": cap}}
        args = CommandBuilder(settings).build_download_command("http://127.0.0.1/owned.mp4", custom_args=legacy.copy())
        if cap:
            assert args[-5:-2] == ["--limit-rate", str(cap), "--no-quiet"]
            assert args.count("--limit-rate") == 1
        else:
            assert not any(v.startswith(("--limit-rate", "--rate-limit", "-r")) for v in args)
        assert "8K" not in args and settings.advanced.custom_yt_dlp_args == legacy
        assert args[args.index("-P") + 1] == r"D:\video"


def test_fixed_ytdlp_accepts_effective_zero_and_nonzero_offline():
    import subprocess
    executable = ROOT / "tools/yt-dlp/yt-dlp.exe"
    if not executable.exists(): pytest.skip("Fixed packaged yt-dlp unavailable")
    settings = AppSettings(); settings.advanced.custom_yt_dlp_args = ["-r8K"]
    for cap in (0, 32768):
        settings.transfers = {"video": {"directory": r"D:\video", "download_limit": cap}}
        args = CommandBuilder(settings).build_download_command("http://127.0.0.1/owned.mp4")
        # Supply only generated rate options, without any input, to exercise
        # the actual pinned option parser with no possible network request.
        rates = args[args.index("--limit-rate"):args.index("--limit-rate") + 2] if "--limit-rate" in args else []
        run = subprocess.run([str(executable), "--ignore-config", *rates, "--simulate", "--"],
                             capture_output=True, text=True, timeout=20)
        assert run.returncode == 2 and "You must provide at least one URL" in run.stderr
        assert "rate limit" not in run.stderr.lower()


@pytest.mark.parametrize("legacy", [["--limit-r", "8K"], ["-qr8K"], ["-qr", "8K"], ["--rate-l=8K"]])
def test_ambiguous_custom_rate_forms_fail_explicitly(legacy):
    from mediadock.core.command_builder import UnsafeCustomArgumentError
    with pytest.raises(UnsafeCustomArgumentError, match="完整选项"):
        CommandBuilder(AppSettings()).build_download_command("http://127.0.0.1/owned.mp4", custom_args=legacy)


@pytest.mark.parametrize("legacy", [["--alias", "--quiet", "-r 8K", "--quiet"],
                                   ["--alias", "--owned-rate", "-r 8K", "--owned-rate"],
                                   ["--alias=--quiet", "-r 8K", "--quiet"]])
def test_dynamic_alias_rejected_without_rewriting_history(legacy):
    from mediadock.core.command_builder import UnsafeCustomArgumentError
    original = legacy.copy()
    settings = AppSettings()
    settings.advanced.custom_yt_dlp_args = legacy.copy()
    with pytest.raises(UnsafeCustomArgumentError, match="不允许自定义参数 --alias"):
        CommandBuilder(settings).build_download_command("http://127.0.0.1/owned.mp4")
    assert settings.advanced.custom_yt_dlp_args == legacy
    settings.advanced.custom_yt_dlp_args = []
    with pytest.raises(UnsafeCustomArgumentError, match="不允许自定义参数 --alias"):
        CommandBuilder(settings).build_download_command("http://127.0.0.1/owned.mp4", custom_args=legacy)
    assert legacy == original


def test_fixed_ytdlp_alias_can_reintroduce_rate_offline():
    import subprocess
    executable = ROOT / "tools/yt-dlp/yt-dlp.exe"
    if not executable.exists(): pytest.skip("Fixed packaged yt-dlp unavailable")
    # No input URL: exercise only the pinned parser. The alias overrides a
    # known option and expands into a forbidden zero rate before URL handling.
    run = subprocess.run([str(executable), "--ignore-config", "--alias", "--quiet", "-r 0",
                          "--quiet", "--simulate", "--"], capture_output=True, text=True, timeout=20)
    assert run.returncode == 2 and "rate limit" in run.stderr.lower()


def test_custom_regex_and_multi_argument_values_are_preserved():
    values = ["--match-title", "-remix", "--replace-in-metadata", "title", "-rpattern", "replacement", "--quiet"]
    args = CommandBuilder(AppSettings()).build_download_command("http://127.0.0.1/owned.mp4", custom_args=values)
    start = args.index("--match-title")
    assert args[start:start + len(values)] == values


@pytest.mark.parametrize("values", [["--match-title", "-remix"], ["--replace-in-metadata", "title", "-rpattern", "replacement"]])
def test_fixed_ytdlp_accepts_preserved_option_values_offline(values):
    import subprocess
    executable = ROOT / "tools/yt-dlp/yt-dlp.exe"
    if not executable.exists(): pytest.skip("Fixed packaged yt-dlp unavailable")
    args = CommandBuilder(AppSettings()).build_download_command("http://127.0.0.1/owned.mp4", custom_args=values)
    start = args.index(values[0])
    projected = args[start:start + len(values)]
    run = subprocess.run([str(executable), "--ignore-config", *projected, "--simulate", "--"], capture_output=True, text=True, timeout=20)
    assert run.returncode == 2 and "You must provide at least one URL" in run.stderr


def test_blank_input_directories_use_their_type_defaults(backend, tmp_path):
    video, http, bt = (str(tmp_path / key) for key in ("video", "http", "bt"))
    Path(http).mkdir()
    assert backend.saveSettings({"videoDirectory": video, "fileDirectory": http, "btDirectory": bt})
    backend.addDownload("http://127.0.0.1/owned.mp4", False, "原始最高", "MP4", "", True, "direct", "")
    assert backend._queue.queue_for("video").tasks[0]["output_path"] == video
    assert backend.addFileDownloads("http://127.0.0.1/owned.bin", "", "owned.bin", 1, False, False)
    from mediadock.core.file_transfer import NAMESPACE
    assert backend._queue.queue_for("http").tasks[0]["raw_options"][NAMESPACE]["directory"] == http


def test_bt_details_show_global_request_and_ack_state(backend, qapp, tmp_path):
    from test_bt_submission_rc7 import ready, settle as submitted
    controller = backend.btController
    ready(controller)
    assert controller.enqueue(str(tmp_path), False, 0, 0)
    submitted(qapp, controller)
    task = backend._queue.queue_for("bt").tasks[0]
    backend.openTaskDetails(task["id"])
    assert backend.saveSettings({"btDownloadLimit": 32768, "btUploadLimit": 16384})
    details = backend.btDetails
    assert details["download_limit"] == 32768 and details["upload_limit"] == 16384
    assert details["rate_status"]["state"] == "pending"
    assert task["raw_options"]["bt"]["download_limit"] == 0
    controller._rate_status = {"state": "failed", "revision": controller._rate_revision, "download": 32768, "upload": 16384}
    assert backend.btDetails["rate_status"]["state"] == "failed"


def test_tree_tristate_collapse_padding_and_stale_generation(qapp):
    model = BtFileModel()
    files = [{"index": i, "path": path, "size": size, "pad": pad} for i, (path, size, pad) in enumerate((
        ("Season/01/a.mkv", 10, False), ("Season/01/b.srt", 20, False), ("Season/02/c.mkv", 30, False), ("Season/.pad/0", 5, True)))]
    model.reset(files); generation = model.generation
    original = list(model.choices)
    assert model.toggleExpanded("Season/01", generation) and model.choices == original
    assert not any(row["path"] == "Season/01/a.mkv" for row in model.rows)
    assert model.selectNode("Season/01", False, generation)
    root = next(i for i, row in enumerate(model.rows) if row["path"] == "Season/")
    assert model.data(model.index(root), Qt.UserRole + 10) == 1
    assert model.choices == [0, 0, 4, 0]
    assert model.data(model.index(root), Qt.UserRole + 3) == "60"
    assert model.toggleExpanded("Season/01", generation) and model.choices == [0, 0, 4, 0]
    assert not model.toggleExpanded("Season/02/c.mkv", generation)
    assert model.selectNode("Season", True, generation) and model.choices == [4, 4, 4, 0]
    model.reset(files)
    assert not model.selectNode("Season", False, generation) and model.choices == [4, 4, 4, 0]
    assert not model.toggleExpanded("Season", generation)


@pytest.mark.parametrize("size", [(900, 500), (1366, 768), (1920, 1080)])
def test_fixed_bt_actions_tree_queue_and_settings_routes(backend, qapp, size):
    engine = QQmlApplicationEngine(); warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend}); engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        window = engine.rootObjects()[0]; window.setWidth(size[0]); window.setHeight(size[1]); backend.setWorkspace("bt"); settle(qapp)
        click(window, window.findChild(QObject, "btAddTask"), qapp)
        import_window = window.findChild(QObject, "btImportWindow")
        files = window.findChild(QObject, "btPreviewFiles")
        files.setProperty("contentY", 4000); settle(qapp)
        for name in ("btDirectory", "btBrowseDirectory", "btEnqueue", "btStart"):
            item = window.findChild(QObject, name); position = item.mapToScene(QPointF(0, 0))
            assert position.y() >= 0 and position.y() + item.height() <= import_window.height(), (name, position, import_window.height())
        assert files.height() >= 56
        queue = window.findChild(QObject, "workspaceTaskArea")
        assert queue.height() >= 90
        position = queue.mapToScene(QPointF(0, 0))
        assert position.y() + queue.height() <= window.height()
        assert not window.findChild(QObject, "taskDownloadLimit") and not window.findChild(QObject, "httpTaskDownloadLimit")
        for route in ("general", "network", "video", "file", "bt", "components", "downloads"):
            backend.openSettings(route); settle(qapp)
            assert window.findChild(QObject, "settingsDialog").property("currentSection") == ("general" if route == "downloads" else route)
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine); settle(qapp)


def test_type_defaults_save_independently_and_rejected_save_is_atomic(backend, tmp_path):
    assert backend.saveSettings({"videoDirectory": str(tmp_path / "v"), "fileDirectory": str(tmp_path / "h"), "btDirectory": str(tmp_path / "b"),
                                 "videoDownloadLimit": 1024, "fileDownloadLimit": 2048, "btDownloadLimit": 4096, "btUploadLimit": 8192})
    original = backend._settings_service.path.read_bytes()
    assert not backend.saveSettings({"videoDirectory": str(tmp_path / "changed"), "btDownloadLimit": -1})
    assert backend._settings_service.path.read_bytes() == original
    model = SettingsService(backend._settings_service.path).load_model()
    assert [model.directory_for(k) for k in ("video", "file", "bt")] == [str(tmp_path / "v"), str(tmp_path / "h"), str(tmp_path / "b")]
    assert [model.limit_for(k) for k in ("video", "file", "bt")] == [1024, 2048, 4096]
    assert model.limit_for("bt", "upload") == 8192
    assert backend._bt_engine.owner.process is None and backend._file_engine.owner.process is None


def test_bt_revision_ack_rejects_old_owner_and_bad_values(backend, qapp):
    controller = backend.btController
    class Owner:
        process = None
        wrong = False
        calls = []
        def request(self, operation, data):
            assert operation == "limits"
            self.calls.append(deepcopy(data))
            return {**data, "download": data["download"] + int(self.wrong), "applied": True}
    owner = Owner(); controller.owner = owner
    controller.set_global_limits(32768, 16384)
    controller._sync_limits(owner); settle(qapp)
    assert controller.rateStatus["state"] == "applied"
    revision = controller._rate_revision
    controller.set_global_limits(0, 0)
    controller._apply((owner, revision), "limits", {"state": "applied", "download": 32768})
    assert controller.rateStatus["state"] == "pending" and controller.rateStatus["download"] == 0
    owner.wrong = True
    with pytest.raises(Exception): controller._sync_limits(owner)
    settle(qapp); assert controller.rateStatus["state"] == "failed"
    controller.set_global_limits(0, 0)
    assert controller._rate_revision > revision + 1
    current = controller._rate_revision
    controller._apply((Owner(), current), "limits", {"state": "applied"})
    assert controller.rateStatus["state"] == "pending"


def test_aria2_global_option_ack_and_failure_keep_owned_process():
    from mediadock.services.aria2_process import Aria2Process, RpcError
    from pathlib import Path
    owner = Aria2Process("unused", Path("unused"))
    process = object(); owner.process = process
    option, calls = {}, []
    def rpc(method, *args):
        calls.append((method, args))
        if method == "changeGlobalOption": option.update(args[0]); return "OK"
        if method == "getGlobalOption": return option
        raise AssertionError(method)
    owner.rpc = rpc
    assert owner.set_download_limit(32768)["state"] == "applied"
    assert option == {"max-overall-download-limit": "32768"} and owner.process is process
    assert owner.set_download_limit(0)["download"] == 0
    owner.rpc = lambda *_: {"max-overall-download-limit": "wrong"}
    with pytest.raises((ValueError, RpcError)): owner.set_download_limit(32768)
    assert owner.process is process
