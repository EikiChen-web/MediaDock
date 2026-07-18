"""Render the source SVG into the Windows ICO used by Nuitka."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "mediadock" / "resources" / "icons" / "mediadock.svg"
DESTINATION = SOURCE.with_suffix(".ico")


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication([])
    renderer = QSvgRenderer(str(SOURCE))
    if not renderer.isValid():
        raise RuntimeError(f"无法读取图标：{SOURCE}")
    image = QImage(256, 256, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, 256, 256))
    painter.end()
    if not image.save(str(DESTINATION), "ICO"):
        raise RuntimeError("Qt 当前构建无法写入 ICO")
    print(DESTINATION)
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
