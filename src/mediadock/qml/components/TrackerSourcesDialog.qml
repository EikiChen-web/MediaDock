import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    required property var theme
    required property var backend
    readonly property var controller: backend.btImports
    property var selectedTasks: []
    modal: true; title: "Tracker 来源"
    width: Math.min(800, parent.width - 36); height: Math.min(700, parent.height - 36)
    anchors.centerIn: parent
    onOpened: selectedTasks = []
    onClosed: controller.cancelSources()
    background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: 12 }
    contentItem: ColumnLayout {
        Text { text: "导入网络：" + root.backend.btController.networkProfile.mode + " · 外部列表不是可信代码或官方保证"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        TextField { id: source; objectName: "trackerSourceUrl"; Layout.fillWidth: true; placeholderText: "HTTP/HTTPS 文本列表 URL（无认证）" }
        RowLayout {
            PrimaryButton { theme: root.theme; text: "获取 / 预览"; enabled: source.text.length > 0; onClicked: root.controller.fetchSource(source.text) }
            PrimaryButton { theme: root.theme; text: "保存来源"; enabled: (root.controller.sourcePreview.valid || 0) > 0 && !root.controller.sourcePreview.invalid; onClicked: root.controller.saveSource() }
        }
        Text { text: "有效 " + (root.controller.sourcePreview.valid || 0) + " · 重复 " + (root.controller.sourcePreview.duplicate || 0) + " · 无效 " + (root.controller.sourcePreview.invalid || 0) + " · 当前模式不可用 " + (root.controller.sourcePreview.unavailable || 0); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: root.controller.message; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        ListView {
            id: sources
            Layout.fillWidth: true; Layout.preferredHeight: 160; clip: true; reuseItems: true
            model: root.controller.sources
            ScrollBar.vertical: ScrollBar {}
            delegate: RowLayout {
                required property var modelData
                width: sources.width; height: 46
                Text { text: modelData.label + " · " + modelData.count + " 条"; color: root.theme.text }
                CheckBox { text: "每日刷新"; checked: modelData.auto; onClicked: root.controller.configureSource(modelData.id, checked, modelData.template) }
                CheckBox { text: "新 public 任务模板"; checked: modelData.template; onClicked: root.controller.configureSource(modelData.id, modelData.auto, checked) }
                PrimaryButton { theme: root.theme; compact: true; text: "刷新"; onClicked: root.controller.refreshSource(modelData.id) }
                PrimaryButton { theme: root.theme; compact: true; text: "删除"; onClicked: root.controller.removeSource(modelData.id) }
            }
        }
        Text { text: "选择 public BT 任务；追加列表会向这些 Tracker 披露内容身份。Private 任务不在此列表。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        ListView {
            id: tasks
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true; reuseItems: true
            model: root.backend.publicBtTasks
            ScrollBar.vertical: ScrollBar {}
            delegate: CheckDelegate {
                required property var modelData
                width: tasks.width; text: modelData.name
                checked: root.selectedTasks.indexOf(modelData.id) >= 0
                onClicked: {
                    var ids = root.selectedTasks.slice(); var pos = ids.indexOf(modelData.id)
                    if (checked && pos < 0) ids.push(modelData.id)
                    if (!checked && pos >= 0) ids.splice(pos, 1)
                    root.selectedTasks = ids
                }
                contentItem: Text { text: parent.text; textFormat: Text.PlainText; color: root.theme.text; elide: Text.ElideMiddle; leftPadding: 32 }
            }
        }
        RowLayout {
            PrimaryButton { theme: root.theme; text: "确认披露并追加到所选任务"; enabled: root.selectedTasks.length > 0 && (root.controller.sourcePreview.valid || 0) > 0 && !root.controller.sourcePreview.invalid; onClicked: root.controller.applySource(root.selectedTasks) }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
