from __future__ import annotations

from mediadock.services.notification_service import NotificationService
from mediadock.services import power_service


def test_notification_setting_disables_all_delivery() -> None:
    delivered: list[tuple[str, str, str]] = []
    service = NotificationService(
        enabled=False,
        fallback=lambda title, message, level: delivered.append((title, message, level)),
    )

    assert service.download_completed("示例") is False
    assert delivered == []


def test_notification_fallback_receives_completed_download() -> None:
    delivered: list[tuple[str, str, str]] = []
    service = NotificationService(
        fallback=lambda title, message, level: delivered.append((title, message, level)),
    )

    assert service.download_completed("示例", r"D:\视频\示例.mkv") is True
    assert delivered == [("下载完成", "示例\nD:\\视频\\示例.mkv", "success")]


def test_keep_awake_state_is_idempotent_off_windows(monkeypatch) -> None:
    monkeypatch.setattr(power_service.os, "name", "posix")
    service = power_service.KeepAwakeService()

    assert service.set_active(True) is True
    assert service.set_active(True) is True
    assert service.active is True
    service.close()
    assert service.active is False
