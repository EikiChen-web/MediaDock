import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    required property var theme
    required property var backend
    readonly property var details: backend.btDetails
    modal: true
    title: "BT 任务详情"
    width: Math.min(850, parent.width - 36)
    height: Math.min(650, parent.height - 36)
    anchors.centerIn: parent
    background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: 12 }
    contentItem: ColumnLayout {
        Text { text: root.details.name || "任务已移除"; textFormat: Text.PlainText; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: "libtorrent " + (root.details.version || "—") + " · " + (root.details.phase || "—") + " · " + (root.details.network || "—"); color: root.theme.text }
        Text { text: JSON.stringify(root.details.hashes || {}); textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: "恢复：" + (root.details.resume || "—") + " · tracker 错误码：" + (root.details.tracker_error || 0) + " · 累计上传：" + (root.details.uploaded || 0) + " B"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: root.details.full_seed ? "完整内容可用；是否上传由当前任务状态决定" : "仅所选内容；不是完整 seed"; color: root.theme.text }
        ListView {
            id: tree
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true; reuseItems: true
            model: root.backend.btDetailFiles
            ScrollBar.vertical: ScrollBar {}
            delegate: Text {
                width: tree.width; height: 28
                text: (model.selected ? "☑ " : "☐ ") + model.path + "  " + model.progressBytes + " / " + model.bytes + " B"
                textFormat: Text.PlainText; color: root.theme.text; elide: Text.ElideMiddle
            }
        }
        RowLayout {
            PrimaryButton { theme: root.theme; text: "复制脱敏诊断"; onClicked: root.backend.copyBtDiagnostics() }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
