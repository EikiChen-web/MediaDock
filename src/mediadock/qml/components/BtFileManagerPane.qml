import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    required property var theme
    required property var controller
    readonly property var state: controller.fileManagementState
    ColumnLayout {
        anchors.fill: parent; spacing: 8
        Text { Layout.fillWidth: true; text: root.state.title || "文件管理"; textFormat: Text.PlainText; color: root.theme.text; font.pixelSize: 16; elide: Text.ElideMiddle }
        Text { objectName: "btFileManagerSubtitle"; Layout.fillWidth: true; text: "已选 " + (root.state.selected || 0) + "/" + (root.state.total_files || 0) + " 个文件 · " + (root.state.phase_text || "无记录") + " · " + (root.state.profile_text || "无记录") + (root.state.private ? " · 私有种子" : ""); color: root.theme.muted; elide: Text.ElideRight }
        Text { Layout.fillWidth: true; text: root.state.root || ""; textFormat: Text.PlainText; color: root.theme.muted; elide: Text.ElideMiddle }
        ListView {
            id: files; objectName: "btManagedFiles"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 56
            model: root.controller.managedFileModel; clip: true; reuseItems: true
            ScrollBar.vertical: ScrollBar {}
            delegate: Rectangle {
                id: row; required property var model; required property int index
                width: files.width - 14; height: 66
                readonly property string key: model.nodeKey
                readonly property int generation: model.treeGeneration
                color: index % 2 ? root.theme.surfaceAlt : root.theme.surface
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 4; spacing: 2
                    RowLayout {
                        Layout.fillWidth: true
                        CheckBox { objectName: "btManagedCheck"; Accessible.name: row.model.path; Accessible.description: "task_id=" + root.state.task_id + ";file_index=" + row.model.fileIndex + ";generation=" + row.generation; tristate: true; checkState: row.model.checkState; enabled: !root.state.busy; nextCheckState: function() { return checkState === Qt.Checked ? Qt.Unchecked : Qt.Checked }; onClicked: root.controller.managedFileModel.selectNode(row.key, checkState === Qt.Checked, row.generation); Layout.preferredWidth: 28; Layout.preferredHeight: 28 }
                        Item { Layout.preferredWidth: Math.min(row.model.depth, 12) * 10 }
                        ToolButton { text: row.model.directory ? (row.model.expanded ? "▾" : "▸") : "▤"; enabled: row.model.directory; Layout.preferredWidth: 28; Layout.preferredHeight: 28; onClicked: root.controller.managedFileModel.toggleExpanded(row.key, row.generation) }
                        Text {
                            Layout.fillWidth: true; text: row.model.basename; textFormat: Text.PlainText; elide: Text.ElideRight; color: root.theme.text
                            HoverHandler { id: names }
                            ToolTip.visible: names.hovered; ToolTip.text: row.model.path
                        }
                        ThemedComboBox { objectName: "btManagedPriority"; Accessible.description: "task_id=" + root.state.task_id + ";file_index=" + row.model.fileIndex + ";generation=" + row.generation; theme: root.theme; Layout.preferredWidth: 92; Layout.preferredHeight: 28; model: ["不下载", "普通", "高"]; property var values: [0, 4, 7]; currentIndex: values.indexOf(row.model.priority); enabled: !root.state.busy; onActivated: { root.controller.managedFileModel.setPriority(row.key, values[currentIndex], row.generation); currentIndex = Qt.binding(function() { return values.indexOf(row.model.priority) }) } }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Rectangle { Layout.fillWidth: true; height: 10; radius: 4; color: root.theme.border; Rectangle { width: parent.width * Math.min(1, row.model.percent / 100); height: parent.height; radius: 4; color: root.theme.accent } }
                        Text { text: row.model.fileState + " · 已验证 " + row.model.verifiedText; color: root.theme.muted; font.pixelSize: 11 }
                        Text { text: "传输 " + row.model.transferredBytes + " B"; color: root.theme.muted; font.pixelSize: 11 }
                    }
                }
            }
        }
        Text { objectName: "btFileOperationStatus"; Layout.fillWidth: true; text: root.state.message || ""; textFormat: Text.PlainText; color: root.theme.text; wrapMode: Text.Wrap; maximumLineCount: 3; elide: Text.ElideRight }
        RowLayout {
            objectName: "btFilesActionBar"; Layout.fillWidth: true
            PrimaryButton { objectName: "btApplyFiles"; theme: root.theme; compact: true; primary: true; text: root.state.can_retry_save ? "重试保存" : root.state.busy ? "正在处理" : "应用文件选择 / 优先级"; enabled: !!root.state.task_id && (!root.state.busy || root.state.can_retry_save); onClicked: root.controller.applyFiles(root.state.task_id, root.state.revision, "priorities") }
            PrimaryButton { objectName: "btRecheckFiles"; theme: root.theme; compact: true; text: "重新校验"; enabled: !!root.state.task_id && !root.state.busy; onClicked: root.controller.applyFiles(root.state.task_id, root.state.revision, "recheck") }
            PrimaryButton { objectName: "btCancelFileOperation"; theme: root.theme; compact: true; text: "取消操作"; enabled: root.state.busy; onClicked: root.controller.cancelFiles(root.state.task_id) }
            Item { Layout.fillWidth: true }
        }
        Text { Layout.fillWidth: true; text: "高优先级不保证按集数连续完成。操作结束保持暂停；关闭此窗口只关闭视图。"; color: root.theme.muted; wrapMode: Text.Wrap; font.pixelSize: 11 }
    }
}
