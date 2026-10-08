"""RC7 source QML scene matrix; fixture evidence, separate from packaged GUI."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--scale", type=float, choices=[1, 1.25, 1.5], required=True)
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9]{4,20}", args.id):
        raise ValueError("Fresh alphanumeric ID required")
    work = ROOT / ".cache/btux" / args.id
    work.mkdir(); (work / "data").mkdir(); (work / "downloads").mkdir()
    os.environ.update(MEDIADOCK_DATA_DIR=str(work / "data"), QT_SCALE_FACTOR=str(args.scale),
                      QT_ENABLE_HIGHDPI_SCALING="0", QT_FONT_DPI="96", QT_SCREEN_SCALE_FACTORS="1",
                      QT_QUICK_CONTROLS_STYLE="Basic", MEDIADOCK_PROJECT_ROOT=str(ROOT),
                      MEDIADOCK_BT_PYTHON=str(ROOT / ".cache/bt2a/venv/Scripts/python.exe"))
    os.environ.pop("QT_QPA_PLATFORM", None)
    from PySide6.QtCore import QObject, QPointF, QUrl, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from mediadock.app import _configure_ui_font, dispose_qml_engine
    from mediadock.core.bt_transfer import make_bt_task
    from mediadock.core.file_transfer import make_file_task
    from mediadock.models.enums import Theme
    from mediadock.ui.backend import AppBackend
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([]); _configure_ui_font(app)
    backend = AppBackend()
    backend._diagnostics.run = lambda _settings: None
    backend._tool_updates._preference_reader = lambda key, default: {"check_on_startup": False} if key == "tool_updates" else default
    backend._thumbnail_cache.fetch = lambda _url: None
    engine = QQmlApplicationEngine(); warnings, shots, geometry = [], [], []
    engine.warnings.connect(lambda values: warnings.extend(value.toString() for value in values))
    result = {"status": "RUNNING", "platform": app.platformName(), "requested_scale": args.scale,
              "UI_SCENE_FIXTURE": True, "screenshots": shots, "geometry": geometry, "warnings": warnings}
    def settle():
        for _ in range(4):
            app.processEvents(); QTest.qWait(25)
    try:
        meta = {"hashes": {"v1": "a" * 40}, "metadata_key": "b" * 64,
                "name": "中文与 English Season · " + "较长的节目名称 " * 8, "private": False,
                "files": [{"index": 0, "path": "中文 English episode.mkv", "size": 100},
                          {"index": 1, "path": "字幕/中文 English.srt", "size": 200}],
                "trackers": [{"url": "http://127.0.0.1:8181/" + "long/path/" * 14 + "announce?passkey=visual-secret", "tier": 0},
                             {"url": "http://127.0.0.1:8182/announce", "tier": 1}]}
        task = backend._queue.enqueue(make_bt_task(meta, str(work / "downloads"), [4, 4], "loopback"))
        meta["files"] = [{"index": i, "path": "中文 日本語 English Season/" + ("deep/" * 5 if i % 2 else "字幕/") + ("長い中文 file name " * 4) + f"{i:02d}.mkv", "size": 10000000 + i} for i in range(47)]
        backend.btController.preview = meta
        backend.btController.files.reset(meta["files"])
        backend._queue.enqueue(make_file_task("https://example.test/owned.bin?token=fixture", str(work / "downloads"), "中文 English owned.bin"))
        backend._queue.enqueue({"id": "owned-video", "url": "https://example.test/video", "title": "中文 English 视频", "resolution": "1080p", "container": "mp4"})
        engine.setInitialProperties({"backend": backend}); engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
        assert engine.rootObjects(), warnings
        window = engine.rootObjects()[0]
        for timer in (backend._startup_diagnostics_timer, backend._startup_update_timer, backend._proxy_timer):
            timer.stop()
        assert app.platformName() == "windows"
        assert abs(window.devicePixelRatio() - args.scale) < .001
        result["device_pixel_ratio"] = window.devicePixelRatio()
        result["logical_font_dpi"] = app.primaryScreen().logicalDotsPerInch()
        assert abs(result["logical_font_dpi"] - 96) < .001
        settings = window.findChild(QObject, "settingsDialog")
        for theme in (Theme.LIGHT, Theme.DARK):
            backend._settings_model.general.theme = theme; backend.stateChanged.emit()
            for physical in ((1366, 768), (1920, 1080)):
                logical = [round(value / args.scale) for value in physical]
                window.resize(*logical); window.show(); window.requestActivate(); settle()
                prefix = f"{theme.value}-{physical[0]}x{physical[1]}"
                def capture(scene, target=window):
                    settle(); path = work / f"{prefix}-{scene}.png"; image = target.grabWindow()
                    assert not image.isNull() and image.save(str(path)), scene
                    shots.append({"scene": scene, "theme": theme.value, "target_physical": physical,
                                  "logical": [target.width(), target.height()], "pixels": [image.width(), image.height()], "path": str(path)})
                for kind in ("video", "http", "bt"):
                    backend.setWorkspace(kind)
                    workspace_scroll = window.findChild(QObject, "workspaceScroll")
                    workspace_flick = workspace_scroll.property("contentItem")
                    workspace_flick.setProperty("contentY", 0)
                    capture("workspace-" + kind)
                    assert window.findChild(QObject, kind + "InputArea").property("visible")
                    workspace_flick.setProperty("contentY", max(0, workspace_flick.property("contentHeight") - workspace_flick.height()))
                    settle()
                    task_list = window.findChild(QObject, kind + "TaskList")
                    top = task_list.mapToScene(QPointF(0, 0)).y()
                    viewport_top = workspace_scroll.mapToScene(QPointF(0, 0)).y()
                    assert task_list.height() >= (32 if kind == "bt" else 140)
                    assert top >= viewport_top - 1 and top + task_list.height() <= viewport_top + workspace_scroll.height() + 1
                    capture("workspace-" + kind + "-tasks")
                    if kind == "bt":
                        tree = window.findChild(QObject, "btPreviewFiles")
                        assert tree.height() >= 56
                        for position in (0, tree.property("contentHeight") / 2, max(0, tree.property("contentHeight") - tree.height())):
                            tree.setProperty("contentY", position); settle()
                            action_bounds = {}
                            for name in ("btDirectory", "btBrowseDirectory", "btEnqueue", "btStart"):
                                item = window.findChild(QObject, name); point = item.mapToScene(QPointF(0, 0))
                                assert point.y() >= 0 and point.y() + item.height() <= window.height() + 1
                                assert point.y() >= tree.mapToScene(QPointF(0, 0)).y() + tree.height() - 1
                                action_bounds[name] = [point.x(), point.y(), item.width(), item.height()]
                            geometry.append({"theme": theme.value, "physical": physical, "scene": "bt-fixed-actions", "tree_y": position, "actions": action_bounds})
                            capture("bt-tree-" + str(round(position)))
                for section in ("general", "network", "video", "file", "bt", "components"):
                    backend.openSettings(section); settle()
                    # Emulate the requested available desktop within the real
                    # Windows/DPR process, without changing the user's display.
                    bounds = {"width": logical[0], "height": logical[1] - 32}
                    settings.setProperty("screenBounds", bounds)
                    settings.resize(min(1000, bounds["width"]), min(740, bounds["height"])); settle()
                    assert settings.width() <= bounds["width"] and settings.height() <= bounds["height"]
                    capture("settings-" + section, settings)
                    if section in {"general", "file", "network", "bt", "video"}:
                        scroll = window.findChild(QObject, section + "SettingsScroll"); flick = scroll.property("contentItem")
                        bottom = max(0, flick.property("contentHeight") - flick.height())
                        flick.setProperty("contentY", bottom); settle()
                        marker = window.findChild(QObject, {"general": "generalLastSetting", "file": "settingsFileDefaultConnections", "network": "networkLastSetting", "bt": "btQueuePolicyLast", "video": "videoLastSetting"}[section])
                        footer = window.findChild(QObject, "settingsActionBar")
                        top = marker.mapToScene(QPointF(0, 0)).y(); footer_top = footer.mapToScene(QPointF(0, 0)).y()
                        assert top >= scroll.mapToScene(QPointF(0, 0)).y() - 1 and top + marker.height() < footer_top
                        assert footer_top + footer.height() <= settings.height() + 1
                        geometry.append({"theme": theme.value, "physical": physical, "section": section,
                                         "available_area_emulated": bounds, "content_height": flick.property("contentHeight"),
                                         "viewport_height": flick.height(), "bottom_y": flick.property("contentY"),
                                         "last_item_y": top, "last_item_height": marker.height(), "footer_y": footer_top})
                        capture("settings-" + section + "-bottom", settings)
                    settings.close(); settle()
                backend.openTaskSettings(task["id"]); settle()
                window.findChild(QObject, "taskSettingsTabs").setProperty("currentIndex", 2); capture("task-trackers")
                window.findChild(QObject, "taskSettingsDialog").close(); settle()
        assert not warnings, warnings
        result["status"] = "PASS"
    except BaseException as error:
        result.update(status="FAIL", error_type=type(error).__name__, error=str(error))
        raise
    finally:
        result["safe_exit"] = backend.prepareExit()
        dispose_qml_engine(engine); settle()
        result["owned_host"] = backend.btController.owner.diagnostics()
        if not result["safe_exit"] or warnings:
            result["status"] = "FAIL"
        (work / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=True), encoding="utf-8")
    assert result["status"] == "PASS"
    print(json.dumps({"status": result["status"], "screenshots": len(shots), "evidence": str(work / "result.json")}))


if __name__ == "__main__":
    main()
