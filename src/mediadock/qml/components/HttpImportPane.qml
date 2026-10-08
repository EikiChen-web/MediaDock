import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "httpImportPane"
    required property var backend
    required property var theme
    readonly property bool batch: urls.text.trim().split(/\n+/).length > 1
    readonly property var tool: backend.fileToolStatus || ({})
    property bool directoryEdited: false
    Connections {
        target: root.backend
        function onStateChanged() { if (!root.directoryEdited) directory.text = root.backend.fileDownloadDirectory }
    }
    function submit(immediate) {
        backend.addFileDownloads(urls.text, directory.text, filename.text, Number(connections.currentText), route.currentIndex === 1, immediate)
    }
    Component.onCompleted: {
        directory.text = backend.fileDownloadDirectory
        connections.currentIndex = [1, 4, 8].indexOf(backend.fileDownloadSettings.default_connections)
        route.currentIndex = backend.fileDownloadSettings.proxy_mode === "configured" ? 1 : 0
    }
    ColumnLayout {
        anchors.fill: parent; spacing: 10
        ScrollView {
            id: formScroll; Layout.fillWidth: true; Layout.fillHeight: true
            clip: true; contentWidth: availableWidth; contentHeight: formContent.implicitHeight
            ColumnLayout {
                id: formContent; width: formScroll.availableWidth - 14; height: implicitHeight; spacing: 8
                Text { text: "普通下载 · HTTP / HTTPS"; color: root.theme.text; font.pixelSize: 17; font.bold: true }
                Text { objectName: "fileToolStatus"; text: root.tool.available ? "aria2 · " + root.tool.version + " · " + root.tool.source : "aria2 不可用：请在组件与诊断中查看"; color: root.theme.muted; textFormat: Text.PlainText }
                ScrollView {
                    Layout.fillWidth: true; Layout.preferredHeight: 70
                    TextArea {
                        id: urls; objectName: "fileDownloadUrls"; Accessible.name: "普通文件 URL"
                        placeholderText: "HTTP/HTTPS 直链，每行一个（最多 20 个）"; wrapMode: TextEdit.WrapAnywhere; color: root.theme.text; selectByMouse: true
                        background: Rectangle { color: root.theme.surfaceAlt; border.color: root.theme.border; radius: 6 }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    TextField { id: filename; objectName: "fileDownloadName"; visible: !root.batch; Layout.fillWidth: true; placeholderText: "确认文件名"; color: root.theme.text; selectByMouse: true }
                    Text { visible: root.batch; text: "按各 URL 文件名批量导入"; color: root.theme.text }
                    PrimaryButton { theme: root.theme; compact: true; visible: !root.batch; text: "从 URL 提取"; onClicked: filename.text = root.backend.fileDownloadPreview(urls.text) }
                    Text { text: "连接数"; color: root.theme.muted }
                    ThemedComboBox { id: connections; objectName: "fileConnections"; theme: root.theme; model: ["1", "4", "8"]; currentIndex: 1 }
                }
                RowLayout {
                    Layout.fillWidth: true
                    TextField { id: directory; objectName: "fileDownloadDirectory"; Layout.fillWidth: true; placeholderText: "保存目录"; color: root.theme.text; selectByMouse: true; onTextEdited: root.directoryEdited = true }
                    PrimaryButton { theme: root.theme; compact: true; text: "浏览"; onClicked: { var chosen = root.backend.chooseDownloadDirectory(directory.text); if (chosen) { root.directoryEdited = true; directory.text = chosen } } }
                    ThemedComboBox { id: route; objectName: "fileProxyMode"; theme: root.theme; model: ["直连", "使用代理规则"] }
                }
                Text { Layout.fillWidth: true; text: "任务连接数与路由仅作用本次导入。目标冲突不会覆盖；停止未确认时保留断点与活动名额。"; color: root.theme.muted; wrapMode: Text.Wrap }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            PrimaryButton { objectName: "fileEnqueue"; theme: root.theme; text: "加入普通下载队列"; enabled: !!root.tool.available && urls.text.trim().length > 0 && directory.text.length > 0 && (root.batch || filename.text.length > 0); onClicked: root.submit(false) }
            PrimaryButton { objectName: "fileStart"; theme: root.theme; primary: true; text: "开始"; enabled: !!root.tool.available && urls.text.trim().length > 0 && directory.text.length > 0 && (root.batch || filename.text.length > 0); onClicked: root.submit(true) }
            Item { Layout.fillWidth: true }
            PrimaryButton { objectName: "fileGlobalSettingsLink"; theme: root.theme; compact: true; text: "普通下载设置"; onClicked: root.backend.openSettings("file") }
        }
    }
}
