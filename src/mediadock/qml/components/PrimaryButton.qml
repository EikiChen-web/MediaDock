import QtQuick
import QtQuick.Controls

Button {
    id: control
    property var theme
    property bool primary: false
    property bool danger: false
    property bool compact: false

    implicitHeight: compact ? 32 : 42
    implicitWidth: Math.max(compact ? 64 : 92, contentItem.implicitWidth + (compact ? 20 : 28))
    hoverEnabled: true
    padding: 0

    contentItem: Text {
        text: control.text
        color: !control.enabled ? control.theme.subtle
             : control.primary ? "white"
             : control.danger ? control.theme.danger
             : control.theme.text
        font.pixelSize: control.compact ? 12 : 14
        font.weight: control.primary ? Font.DemiBold : Font.Medium
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    background: Rectangle {
        radius: control.compact ? control.theme.radiusSmall : control.theme.radius
        border.width: control.primary ? 0 : 1
        border.color: control.danger ? control.theme.danger : control.theme.border
        color: {
            if (!control.enabled)
                return control.theme.surfaceAlt
            if (control.down)
                return control.primary ? Qt.darker(control.theme.accent, 1.18) : control.theme.surfaceAlt
            if (control.hovered)
                return control.primary ? control.theme.accentHover : control.theme.cardHover
            return control.primary ? control.theme.accent : control.theme.surface
        }
        Behavior on color { ColorAnimation { duration: 120 } }
    }
}
