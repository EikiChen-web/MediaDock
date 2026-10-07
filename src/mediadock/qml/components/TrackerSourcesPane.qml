import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "trackerSourcesPane"
    required property var theme
    required property var backend
    readonly property var controller: backend.btImports
    spacing: 12
    Text { text: "Tracker 来源管理"; color: root.theme.text; font.pixelSize: 17 }
    Text { text: "外部列表仅作为候选地址；应用到现有任务请打开该任务的任务设置 → Tracker，并明确确认披露。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    TextField { id: source; objectName: "trackerSourceUrl"; Layout.fillWidth: true; placeholderText: "HTTP/HTTPS 来源 URL（无认证）"; selectByMouse: true }
    Flow {
        Layout.fillWidth: true; spacing: 8
        PrimaryButton { theme: root.theme; text: "获取 / 预览"; enabled: source.text.length > 0 && !root.controller.busy; onClicked: root.controller.fetchSource(source.text) }
        PrimaryButton { objectName: "saveTrackerSource"; theme: root.theme; text: "保存来源"; enabled: (root.controller.sourcePreview.valid || 0) > 0 && !root.controller.sourcePreview.invalid; onClicked: root.controller.saveSource() }
    }
    Text { text: "有效 " + (root.controller.sourcePreview.valid || 0) + " · 重复 " + (root.controller.sourcePreview.duplicate || 0) + " · 无效 " + (root.controller.sourcePreview.invalid || 0) + " · 当前模式不可用 " + (root.controller.sourcePreview.unavailable || 0) + " · ETag " + (root.controller.sourcePreview.etag_cached ? "已缓存" : "未缓存"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text { text: root.controller.message; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    ListView {
        id: preview; objectName: "trackerSourcePreview"; Layout.fillWidth: true; Layout.preferredHeight: count ? 100 : 0; clip: true
        model: root.controller.sourcePreview.labels || []
        ScrollBar.vertical: ScrollBar {}
        delegate: Text { required property string modelData; width: preview.width; height: 28; text: modelData; textFormat: Text.PlainText; elide: Text.ElideMiddle; color: root.theme.text }
    }
    ListView {
        id: savedSources; objectName: "savedTrackerSources"
        Layout.fillWidth: true; Layout.preferredHeight: Math.min(330, contentHeight)
        clip: true; spacing: 12
        ScrollBar.vertical: ScrollBar {}
        model: root.controller.sources
        delegate: ColumnLayout {
            id: sourceRow
            required property var modelData
            width: savedSources.width - 14; height: implicitHeight
            Text { text: sourceRow.modelData.label + " · 有效 " + sourceRow.modelData.valid + " / 重复 " + sourceRow.modelData.duplicate + " / 无效 " + sourceRow.modelData.invalid + " · ETag " + (sourceRow.modelData.etag_cached ? "已缓存" : "未缓存") + " · " + (sourceRow.modelData.cache_valid ? "有效缓存" : "无缓存"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
            Text { text: "最近刷新：" + (sourceRow.modelData.fetched_at ? new Date(sourceRow.modelData.fetched_at * 1000).toLocaleString() : "未刷新"); color: root.theme.muted; Layout.fillWidth: true }
            Flow {
                Layout.fillWidth: true; spacing: 8
                CheckBox { id: automatic; text: "每日刷新"; checked: sourceRow.modelData.auto }
                CheckBox { id: template; text: "新 public 任务模板"; checked: sourceRow.modelData.template }
                PrimaryButton { theme: root.theme; compact: true; text: "保存"; onClicked: root.controller.configureSource(sourceRow.modelData.id, automatic.checked, template.checked) }
                PrimaryButton { theme: root.theme; compact: true; text: "刷新"; enabled: !root.controller.busy; onClicked: root.controller.refreshSource(sourceRow.modelData.id) }
                PrimaryButton { theme: root.theme; compact: true; text: "预览"; onClicked: root.controller.refreshSource(sourceRow.modelData.id) }
                PrimaryButton { theme: root.theme; compact: true; text: "删除"; onClicked: root.controller.removeSource(sourceRow.modelData.id) }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: root.theme.border }
        }
    }
    Text { objectName: "btLastSetting"; text: "来源模板仅作用新 public 任务；已有任务须在 Tracker 设置中明确采用。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
}
