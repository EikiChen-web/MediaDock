import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    required property var theme
    required property var backend
    readonly property var details: backend.btDetails
    property bool showTrackers: false
    modal: true
    title: "BT 任务详情"
    width: Math.min(850, parent.width - 36)
    height: Math.min(650, parent.height - 36)
    anchors.centerIn: parent
    onOpened: { confirmProfile.checked = false; showTrackers = false; trackerPanel.selectedId = "" }
    background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: 12 }
    contentItem: ColumnLayout {
        Text { text: root.details.name || "任务已移除"; textFormat: Text.PlainText; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: "libtorrent " + (root.details.version || "—") + " · Host " + (root.details.host_version || "—") + " · " + (root.details.phase || "—") + " · " + (root.details.network || "—"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: JSON.stringify(root.details.hashes || {}); textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: "恢复：" + (root.details.resume || "—") + " · tracker：" + (root.details.tracker_state || "idle") + " · 最后错误码：" + (root.details.tracker_error || 0) + " · 累计上传：" + (root.details.uploaded || 0) + " B"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: "下载限速：" + (root.details.download_limit || "不限") + " · 上传限速：" + (root.details.upload_limit || "不限") + "（B/s）"; color: root.theme.muted }
        Text { text: root.details.full_seed ? "完整内容可用；是否上传由当前任务状态决定" : "仅所选内容；不是完整 seed"; color: root.theme.text }
        Text { text: "已连接下载方 " + (root.details.connected_downloaders || 0) + " · 已连接做种方 " + (root.details.connected_seeds || 0) + "（不是全网数量）"; color: root.theme.text }
        Text { text: "任务 profile：" + JSON.stringify(root.details.profile || {}); textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { visible: root.details.private || false; text: "Private torrent：仅授权 tracker；DHT / PEX / LSD 和手动 peer 已禁用。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        CheckBox { id: confirmProfile; visible: !root.details.profile_matches; text: "我确认该任务改用当前活动 BT profile（可能改变出口）" }
        RowLayout {
            PrimaryButton { theme: root.theme; compact: true; text: "文件"; onClicked: root.showTrackers = false }
            PrimaryButton { theme: root.theme; compact: true; text: "Tracker"; onClicked: root.showTrackers = true }
        }
        BtTrackersPanel { id: trackerPanel; theme: root.theme; backend: root.backend; visible: root.showTrackers; Layout.fillWidth: true; Layout.fillHeight: true }
        ListView {
            id: tree
            visible: !root.showTrackers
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
            PrimaryButton { theme: root.theme; text: "应用当前 profile"; visible: !root.details.profile_matches; enabled: (root.details.can_adopt || false) && confirmProfile.checked; onClicked: { root.backend.btController.adoptCurrentProfile(root.details.task_id); confirmProfile.checked = false } }
            PrimaryButton { theme: root.theme; text: "复制脱敏诊断"; onClicked: root.backend.copyBtDiagnostics() }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
