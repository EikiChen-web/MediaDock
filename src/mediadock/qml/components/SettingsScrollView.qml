import QtQuick
import QtQuick.Controls

ScrollView {
    id: root
    clip: true
    contentWidth: availableWidth
    WheelHandler {
        target: null
        acceptedDevices: PointerDevice.TouchPad
        onWheel: function(event) {
            var delta = event.pixelDelta.y
            if (!delta || !root.contentItem) { event.accepted = false; return }
            var flick = root.contentItem
            flick.cancelFlick()
            flick.contentY = Math.max(0, Math.min(Math.max(0, flick.contentHeight - flick.height), flick.contentY - delta))
            event.accepted = true
        }
    }
}
