from __future__ import annotations

import json

from mediadock.models.enums import ContainerFormat, CookieMode, ProxyMode, QualityPreset, SiteType
from mediadock.models.settings import AppSettings, default_download_directory
from mediadock.services.settings_service import DEFAULT_SETTINGS, SettingsService


def test_defaults_match_first_run_requirements(tmp_path) -> None:
    service = SettingsService(tmp_path / "settings.json")

    assert service.get("download_directory") == default_download_directory()
    assert service.get("network.proxy_url") == "http://127.0.0.1:7897"
    assert service.get("cookie_mode") == "firefox"
    assert service.get("default_quality") == "original"
    assert service.get("default_container") == "mkv"
    assert service.get("concurrent_downloads") == 1
    assert service.get("archive_enabled") is True
    assert service.get("sleep_interval_min") == 8
    assert service.get("sleep_interval_max") == 15


def test_atomic_save_and_reload_preserves_unknown_keys(tmp_path) -> None:
    path = tmp_path / "settings.json"
    service = SettingsService(path)
    service.update(
        {
            "theme": "light",
            "future_setting": {"enabled": True},
            "site_cookie_modes": {"bilibili": "firefox"},
        },
        save=True,
    )

    assert path.exists()
    assert not list(tmp_path.glob("*.tmp"))
    reloaded = SettingsService(path)
    assert reloaded.get("theme") == "light"
    assert reloaded.get("future_setting.enabled") is True
    assert reloaded.get("site_cookie_modes.youtube") == "firefox"
    assert reloaded.get("site_cookie_modes.bilibili") == "firefox"


def test_dotted_set_and_listener(tmp_path) -> None:
    service = SettingsService(tmp_path / "settings.json")
    changes: list[dict[str, object]] = []
    service.subscribe(changes.append)

    service.set("site_cookie_modes.youtube", "none")

    assert service.get("site_cookie_modes.youtube") == "none"
    assert changes[-1]["site_cookie_modes"]["youtube"] == "none"


def test_invalid_json_falls_back_without_overwriting_source(tmp_path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{not valid json", encoding="utf-8")
    service = SettingsService(path)

    assert service.settings == DEFAULT_SETTINGS
    assert service.last_error
    assert path.read_text(encoding="utf-8") == "{not valid json"


def test_saved_json_handles_chinese_paths(tmp_path) -> None:
    path = tmp_path / "settings.json"
    service = SettingsService(path)
    service.set("download_directory", r"D:\视频 下载", save=True)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["download_directory"] == r"D:\视频 下载"


def test_typed_model_round_trip_and_flat_mapping(tmp_path) -> None:
    service = SettingsService(tmp_path / "typed.json")
    service.update(
        {
            "download_directory": r"D:\媒体",
            "default_quality": "2160p",
            "network": {"default_route": "direct"},
        }
    )

    model = service.load_model()
    assert isinstance(model, AppSettings)
    assert model.general.download_directory == r"D:\媒体"
    assert model.general.quality is QualityPreset.UHD_4K
    assert model.network.default_route is ProxyMode.DIRECT

    model.general.container = ContainerFormat.MP4
    service.set("future_setting", 42)
    service.save_model(model)
    reloaded = SettingsService(service.path)
    assert reloaded.get("default_container") == "mp4"
    assert reloaded.get("future_setting") == 42


def test_missing_bilibili_override_inherits_global_cookie(tmp_path) -> None:
    path = tmp_path / "inherit.json"
    service = SettingsService(path)
    service.update(
        {
            "cookie_mode": "firefox",
            "site_cookie_modes": {"youtube": "firefox"},
        },
        save=True,
    )

    model = service.load_model()
    assert model.cookies.bilibili_mode is None
    assert model.cookies.mode_for(SiteType.BILIBILI) is CookieMode.FIREFOX
    assert "bilibili" not in service.get("site_cookie_modes")


def test_explicit_bilibili_none_override_survives_round_trip(tmp_path) -> None:
    path = tmp_path / "explicit-none.json"
    service = SettingsService(path)
    service.update(
        {
            "cookie_mode": "firefox",
            "site_cookie_modes": {"bilibili": "none"},
        },
        save=True,
    )

    model = service.load_model()
    assert model.cookies.bilibili_mode is CookieMode.NONE
    assert model.cookies.mode_for(SiteType.BILIBILI) is CookieMode.NONE
    assert service.get("site_cookie_modes.bilibili") == "none"


def test_loads_nested_app_settings_json_as_flat_controller_data(tmp_path) -> None:
    path = tmp_path / "nested.json"
    nested = AppSettings().to_dict()
    nested["network"]["default_route"] = "proxy"
    nested["general"]["download_directory"] = r"E:\视频"
    nested["network"]["youtube_require_proxy"] = False
    nested["advanced"]["future_option"] = "kept"
    path.write_text(json.dumps(nested, ensure_ascii=False), encoding="utf-8")

    service = SettingsService(path)
    assert service.get("download_directory") == r"E:\视频"
    assert service.get("youtube_proxy_required") is None
    assert service.load_model().network.default_route is ProxyMode.PROXY
    assert service.get("advanced.future_option") == "kept"

    service.save()
    reopened = SettingsService(path)
    assert reopened.get("advanced.future_option") == "kept"
