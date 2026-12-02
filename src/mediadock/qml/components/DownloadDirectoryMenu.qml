import QtQuick
import QtQuick.Controls

PrimaryButton {
    id: button
    required property var backend
    required property string kind
    required property string defaultDirectory
    signal selected(string path)
    objectName: kind + "DirectoryMenu"
    compact: true
    text: "上次下载目录 ▾"
    onClicked: choices.open()
    Menu {
        id: choices
        y: button.height
        MenuItem {
            objectName: button.kind + "RecallDirectory"
            text: button.backend.lastDownloadDirectories[button.kind] ? "上次下载目录" : "上次下载目录（未记录）"
            onTriggered: {
                const path = button.backend.recallDownloadDirectory(button.kind)
                if (path) button.selected(path)
            }
        }
        MenuItem { objectName: button.kind + "DefaultDirectory"; text: "默认目录"; onTriggered: button.selected(button.defaultDirectory) }
    }
}
