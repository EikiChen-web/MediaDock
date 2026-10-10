import QtQuick
import QtQuick.Controls

ApplicationWindow {
    id: root
    required property var backend
    required property var theme
    required property var ownerWindow
    required property string windowKind
    transientParent: ownerWindow
    flags: Qt.Dialog | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowCloseButtonHint
    visible: false
    color: theme.surface
    palette: ownerWindow.palette
    property var screenBounds: ({width: 940, height: 640})
    minimumWidth: Math.min(640, screenBounds.width)
    minimumHeight: Math.min(420, screenBounds.height)
    maximumWidth: screenBounds.width
    maximumHeight: screenBounds.height
    function open() {
        var geometry = backend.btWindowGeometry(windowKind, ownerWindow.screen.name)
        screenBounds = geometry.bounds
        width = geometry.width; height = geometry.height; x = geometry.x; y = geometry.y
        visible = true; raise(); requestActivate()
    }
    Shortcut { sequence: "Escape"; enabled: root.visible; onActivated: root.close() }
    onClosing: {
        backend.saveBtWindowGeometry(windowKind, x, y, width, height)
        Qt.callLater(function() { if (ownerWindow.visible) { ownerWindow.raise(); ownerWindow.requestActivate() } })
    }
}
