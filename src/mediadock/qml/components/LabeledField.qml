import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    property var theme
    property alias label: labelItem.text
    property alias text: field.text
    property alias placeholderText: field.placeholderText
    property alias readOnly: field.readOnly
    property alias echoMode: field.echoMode
    property alias inputMethodHints: field.inputMethodHints
    signal editingFinished()
    spacing: 7

    Text {
        id: labelItem
        color: root.theme.muted
        font.pixelSize: 12
        font.weight: Font.Medium
    }
    TextField {
        id: field
        Layout.fillWidth: true
        implicitHeight: 42
        color: root.theme.text
        placeholderTextColor: root.theme.subtle
        selectByMouse: true
        selectionColor: root.theme.accent
        selectedTextColor: "white"
        background: Rectangle {
            color: root.theme.surface
            radius: root.theme.radiusSmall
            border.width: field.activeFocus ? 2 : 1
            border.color: field.activeFocus ? root.theme.accent : root.theme.border
        }
        onEditingFinished: root.editingFinished()
    }
}
