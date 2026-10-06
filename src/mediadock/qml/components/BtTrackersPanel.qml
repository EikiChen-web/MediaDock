import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    required property var theme
    required property var backend
    readonly property var snapshot: backend.btTrackers
    property string selectedId: ""
    Text { text: "配置 r" + (root.snapshot.revision || 0) + " · " + (root.snapshot.application || "未知"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text { text: "地址默认隐藏路径与查询。编辑替换完整地址；排序查看不会改变 tier。未知字段显示未知。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    ListView {
        id: list
        Layout.fillHeight: true; Layout.fillWidth: true; clip: true; reuseItems: true
        model: root.snapshot.rows || []
        ScrollBar.vertical: ScrollBar {}
        delegate: ItemDelegate {
            required property var modelData
            width: list.width; height: 60
            onClicked: root.selectedId = modelData.id
            contentItem: Text {
                text: (root.selectedId === modelData.id ? "● " : "") + modelData.label + "\n"
                    + modelData.source + " · tier " + modelData.tier + " · " + modelData.state
                    + " · 错误 " + (modelData.error_code === null ? "未知" : modelData.error_code)
                    + " · 可通告 " + (modelData.next_allowed === null ? "未知" : new Date(modelData.next_allowed * 1000).toLocaleTimeString())
                textFormat: Text.PlainText; elide: Text.ElideMiddle; color: root.theme.text
            }
        }
    }
    TextArea { id: input; objectName: "trackerInput"; Layout.fillWidth: true; Layout.preferredHeight: 75; placeholderText: "完整 Tracker 地址；可粘贴多行"; enabled: !root.snapshot.private; wrapMode: Text.Wrap }
    RowLayout {
        PrimaryButton { theme: root.theme; text: "添加"; enabled: !root.snapshot.private && input.text.length > 0; onClicked: root.backend.btController.editTracker(root.snapshot.task_id, "add", "", input.text) }
        PrimaryButton { theme: root.theme; text: "替换所选"; enabled: !root.snapshot.private && root.selectedId.length > 0 && input.text.length > 0; onClicked: root.backend.btController.editTracker(root.snapshot.task_id, "edit", root.selectedId, input.text) }
        PrimaryButton { theme: root.theme; text: "删除所选"; enabled: !root.snapshot.private && root.selectedId.length > 0; onClicked: { root.backend.btController.editTracker(root.snapshot.task_id, "delete", root.selectedId, ""); root.selectedId = "" } }
    }
    RowLayout {
        PrimaryButton { theme: root.theme; text: "恢复原始列表"; enabled: !root.snapshot.private; onClicked: root.backend.btController.editTracker(root.snapshot.task_id, "restore", "", "") }
        PrimaryButton { theme: root.theme; text: "重新通告"; enabled: root.snapshot.can_announce || false; onClicked: root.backend.btController.announceTrackers(root.snapshot.task_id) }
    }
    Text { text: root.backend.btController.message; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
}
