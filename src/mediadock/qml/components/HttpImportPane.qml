import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "httpImportPane"
    required property var backend
    required property var theme
    readonly property var tool: backend.fileToolStatus || ({})
    readonly property bool batch: urls.text.trim().split(/\n+/).filter(function(x) { return x.trim().length > 0 }).length > 1
    property bool directoryEdited: false
    property bool filenameEdited: false
    function submit(immediate, text) {
        var input = text === undefined ? urls.text : text
        var multiple = input.trim().split(/\n+/).length > 1
        // Batch input has its own URLs; a single replacement still uses its
        // own suggested name, rather than the main input's edited filename.
        var name = multiple ? "" : (text === undefined ? (filename.text || backend.fileSuggestedName(input)) : backend.fileSuggestedName(input))
        return backend.addFileDownloads(input, directory.text, name, Number(connections.currentText), route.currentIndex === 1, immediate)
    }
    Component.onCompleted: {
        directory.text = backend.fileDownloadDirectory
        connections.currentIndex = Math.max(0, [1, 4, 8].indexOf(backend.fileDownloadSettings.default_connections))
        route.currentIndex = backend.fileDownloadSettings.proxy_mode === "configured" ? 1 : 0
    }
    Connections {
        target: root.backend
        function onStateChanged() { if (!root.directoryEdited) directory.text = root.backend.fileDownloadDirectory }
    }
    RowLayout {
        anchors.fill: parent; spacing: 8
        ScrollView {
            Layout.fillWidth: true; Layout.preferredHeight: 38; clip: true
            TextArea {
                id: urls; objectName: "fileDownloadUrls"; Accessible.name: "普通文件 URL"
                placeholderText: "HTTP / HTTPS 文件链接，多条链接可使用批量导入"
                color: root.theme.text; selectByMouse: true; wrapMode: TextEdit.NoWrap
                onTextChanged: if (!root.filenameEdited) filename.text = root.backend.fileSuggestedName(text)
                background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: 6 }
            }
        }
        PrimaryButton { objectName: "fileStart"; theme: root.theme; compact: true; primary: true; text: "下载"; enabled: !!root.tool.available && urls.text.trim().length > 0; onClicked: root.submit(true) }
        PrimaryButton { objectName: "fileOptions"; theme: root.theme; compact: true; text: "选项"; onClicked: options.open() }
        PrimaryButton { objectName: "fileBatch"; theme: root.theme; compact: true; text: root.batch ? "批量（" + urls.text.trim().split(/\n+/).length + "）" : "批量"; onClicked: batchDialog.open() }
    }
    Dialog {
        id: options; objectName: "fileOptionsDialog"; parent: Overlay.overlay; anchors.centerIn: parent
        modal: true; title: "普通下载 · 本次选项"; width: Math.min(700, parent.width - 32); height: Math.min(370, parent.height - 32)
        background: Rectangle { color: root.theme.surface; radius: 12; border.color: root.theme.border }
        contentItem: ColumnLayout {
            ScrollView {
                id: optionsScroll; Layout.fillWidth: true; Layout.fillHeight: true; contentWidth: availableWidth; clip: true
                ColumnLayout {
                    width: optionsScroll.availableWidth; spacing: 10
                    Text { objectName: "fileToolStatus"; Layout.fillWidth: true; text: root.tool.available ? "aria2 · " + root.tool.version : "aria2 不可用，请检查组件"; color: root.theme.muted; wrapMode: Text.Wrap }
                    Text { text: "文件名"; color: root.theme.muted; visible: !root.batch }
                    RowLayout {
                        Layout.fillWidth: true; visible: !root.batch
                        TextField { id: filename; objectName: "fileDownloadName"; Layout.fillWidth: true; placeholderText: "从链接建议，可修改"; color: root.theme.text; selectByMouse: true; onTextEdited: root.filenameEdited = true }
                        PrimaryButton { theme: root.theme; compact: true; text: "从 URL 提取"; onClicked: { root.filenameEdited = false; filename.text = root.backend.fileSuggestedName(urls.text) } }
                    }
                    Text { text: root.batch ? "批量任务分别使用各链接的文件名" : "保存目录"; color: root.theme.muted }
                    RowLayout {
                        Layout.fillWidth: true
                        TextField { id: directory; objectName: "fileDownloadDirectory"; Layout.fillWidth: true; color: root.theme.text; selectByMouse: true; onTextEdited: root.directoryEdited = true }
                        PrimaryButton { theme: root.theme; compact: true; text: "浏览"; onClicked: { var chosen = root.backend.chooseDownloadDirectory(directory.text); if (chosen) { root.directoryEdited = true; directory.text = chosen } } }
                        DownloadDirectoryMenu { theme: root.theme; backend: root.backend; kind: "file"; defaultDirectory: backend.fileDownloadDirectory; onSelected: path => { root.directoryEdited = true; directory.text = path } }
                    }
                    RowLayout {
                        Text { text: "连接数"; color: root.theme.muted }
                        ThemedComboBox { id: connections; objectName: "fileConnections"; theme: root.theme; model: ["1", "4", "8"] }
                        ThemedComboBox { id: route; objectName: "fileProxyMode"; theme: root.theme; model: ["本次直连", "本次使用代理规则"] }
                    }
                    Text { Layout.fillWidth: true; text: "本次选项只用于新建任务。全局默认值在设置中保存；目标冲突不覆盖，停止未确认时保留工作文件和名额。"; color: root.theme.muted; wrapMode: Text.Wrap }
                }
            }
            RowLayout {
                PrimaryButton { objectName: "fileEnqueue"; theme: root.theme; compact: true; text: "仅加入队列"; enabled: !!root.tool.available && urls.text.trim().length > 0; onClicked: if (root.submit(false)) options.close() }
                Item { Layout.fillWidth: true }
                PrimaryButton { objectName: "fileGlobalSettingsLink"; theme: root.theme; compact: true; text: "全局默认设置"; onClicked: { options.close(); root.backend.openSettings("file") } }
                PrimaryButton { theme: root.theme; compact: true; text: "完成"; onClicked: options.close() }
            }
        }
    }
    Dialog {
        id: batchDialog; objectName: "fileBatchDialog"; parent: Overlay.overlay; anchors.centerIn: parent
        title: "普通下载 · 批量导入"; modal: true; width: Math.min(720, parent.width - 32); height: Math.min(420, parent.height - 32)
        onOpened: batchText.text = urls.text
        background: Rectangle { color: root.theme.surface; radius: 12; border.color: root.theme.border }
        contentItem: ColumnLayout {
            Text { text: "每行一个 HTTP / HTTPS 链接，最多 20 个。使用本次目录、连接数和路由。"; color: root.theme.muted; Layout.fillWidth: true; wrapMode: Text.Wrap }
            ScrollView {
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                TextArea { id: batchText; objectName: "fileBatchUrls"; color: root.theme.text; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; placeholderText: "每行一个链接" }
            }
            RowLayout {
                PrimaryButton { objectName: "fileBatchStart"; theme: root.theme; compact: true; primary: true; text: "下载"; enabled: !!root.tool.available; onClicked: if (root.submit(true, batchText.text)) { urls.text = batchText.text; batchDialog.close() } }
                PrimaryButton { objectName: "fileBatchEnqueue"; theme: root.theme; compact: true; text: "仅加入队列"; enabled: !!root.tool.available; onClicked: if (root.submit(false, batchText.text)) { urls.text = batchText.text; batchDialog.close() } }
                Item { Layout.fillWidth: true }
                PrimaryButton { theme: root.theme; compact: true; text: "取消"; onClicked: batchDialog.close() }
            }
        }
    }
}
