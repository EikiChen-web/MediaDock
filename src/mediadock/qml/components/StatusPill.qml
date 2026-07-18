import QtQuick
import QtQuick.Layouts

Rectangle {
    id: root
    property var theme
    property string text: ""
    property color statusColor: theme.muted
    implicitWidth: row.implicitWidth + 20
    implicitHeight: 30
    radius: 15
    color: Qt.rgba(statusColor.r, statusColor.g, statusColor.b, theme.dark ? 0.14 : 0.10)
    border.width: 1
    border.color: Qt.rgba(statusColor.r, statusColor.g, statusColor.b, 0.30)

    RowLayout {
        id: row
        anchors.centerIn: parent
        spacing: 7
        Rectangle {
            Layout.preferredWidth: 7
            Layout.preferredHeight: 7
            radius: 4
            color: root.statusColor
        }
        Text {
            text: root.text
            color: root.theme.text
            font.pixelSize: 12
            font.weight: Font.Medium
        }
    }
}
