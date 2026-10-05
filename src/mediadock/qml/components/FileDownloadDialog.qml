import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    objectName: "fileDownloadDialog"
    required property var backend
    required property var theme
    width: Math.min(parent ? parent.width - 32 : 660, 660)
    height: Math.min(parent ? parent.height - 32 : 740, 740)
    modal: true
    padding: 20
    closePolicy: Popup.CloseOnEscape
    background: Rectangle { color: root.theme.surface; radius: root.theme.radiusLarge; border.color: root.theme.border }
    readonly property bool batch: urls.text.trim().split(/\n+/).length > 1
    readonly property var tool: backend.fileToolStatus || ({})
    function submit(immediate) {
        if (!backend.saveFileDownloadSettings(Number(connections.currentText), route.currentIndex === 1, proxy.text)) return
        if (backend.addFileDownloads(urls.text, directory.text, filename.text, Number(connections.currentText), route.currentIndex === 1, immediate)) close()
    }
    onOpened: {
        if (!directory.text) directory.text = backend.currentDownloadDirectory
        var settings = backend.fileDownloadSettings
        connections.currentIndex = [1, 4, 8].indexOf(settings.default_connections)
        route.currentIndex = settings.proxy_mode === "configured" ? 1 : 0
        proxy.text = settings.http_proxy
    }
    contentItem: ScrollView {
        id: formScroll
        clip: true
        contentWidth: availableWidth
        ColumnLayout {
        width: formScroll.availableWidth
        spacing: 10
        Text { text: "普通文件下载"; color: root.theme.text; font.pixelSize: 19; font.bold: true }
        Text { Layout.fillWidth: true; text: "公共 HTTP/HTTPS GET 直链；每行一个独立文件，最多 20 个。"; color: root.theme.muted; wrapMode: Text.Wrap }
        Text { objectName: "fileToolStatus"; Layout.fillWidth: true; text: root.tool.available ? "aria2 · " + root.tool.version + " · " + root.tool.source : "aria2 不可用：普通文件下载暂不可用，视频功能仍可使用"; color: root.theme.muted; wrapMode: Text.Wrap; textFormat: Text.PlainText }
        ScrollView {
            Layout.fillWidth: true; Layout.preferredHeight: 110
            TextArea {
                id: urls; objectName: "fileDownloadUrls"; Accessible.name: "普通文件 URL"; placeholderText: "https://example.org/file.zip"
                wrapMode: TextEdit.WrapAnywhere; color: root.theme.text; selectByMouse: true
                background: Rectangle { color: root.theme.surfaceAlt; border.color: root.theme.border; radius: 6 }
            }
        }
        Text { text: "保存目录"; color: root.theme.muted }
        RowLayout {
            Layout.fillWidth: true
            TextField { id: directory; objectName: "fileDownloadDirectory"; Layout.fillWidth: true; color: root.theme.text; selectByMouse: true; background: Rectangle { color: root.theme.surfaceAlt; border.color: root.theme.border; radius: 6 } }
            PrimaryButton { theme: root.theme; compact: true; text: "浏览"; onClicked: { var chosen = root.backend.chooseDownloadDirectory(directory.text); if (chosen) directory.text = chosen } }
        }
        Text { text: root.batch ? "目标文件名（确认后加入）" : "目标文件名（必须确认）"; color: root.theme.muted }
        RowLayout {
            visible: !root.batch; Layout.fillWidth: true
            TextField { id: filename; objectName: "fileDownloadName"; Layout.fillWidth: true; color: root.theme.text; selectByMouse: true; background: Rectangle { color: root.theme.surfaceAlt; border.color: root.theme.border; radius: 6 } }
            PrimaryButton { theme: root.theme; compact: true; text: "从 URL 提取"; onClicked: filename.text = root.backend.fileDownloadPreview(urls.text) }
        }
        ScrollView {
            visible: root.batch; Layout.fillWidth: true; Layout.preferredHeight: 90
            TextArea { text: root.backend.fileDownloadPreview(urls.text); readOnly: true; textFormat: TextEdit.PlainText; color: root.theme.text; wrapMode: TextEdit.WrapAnywhere }
        }
        RowLayout {
            Text { text: "每文件连接数"; color: root.theme.muted }
            ThemedComboBox { id: connections; objectName: "fileConnections"; theme: root.theme; model: ["1", "4", "8"]; currentIndex: 1 }
            ThemedComboBox { id: route; objectName: "fileProxyMode"; theme: root.theme; model: ["直连", "使用普通文件 HTTP 代理"] }
        }
        TextField { id: proxy; objectName: "fileHttpProxy"; Accessible.name: "普通文件 HTTP 代理"; visible: route.currentIndex === 1; Layout.fillWidth: true; placeholderText: "http://host:port（不支持账号密码）"; color: root.theme.text; selectByMouse: true; background: Rectangle { color: root.theme.surfaceAlt; border.color: root.theme.border; radius: 6 } }
        Text { Layout.fillWidth: true; text: "连接数与代理选项保存为普通文件默认设置；已有任务保持创建时设置。"; color: root.theme.muted; wrapMode: Text.Wrap }
        Text { Layout.fillWidth: true; text: "已存在的目标不会覆盖。暂停后保留断点；服务器无法可靠续传时会停止并保留工作文件。"; color: root.theme.muted; wrapMode: Text.Wrap }
        Item { Layout.fillHeight: true }
        RowLayout {
            Layout.fillWidth: true
            PrimaryButton { objectName: "fileEnqueue"; theme: root.theme; text: "加入队列"; enabled: !!root.tool.available && urls.text.trim().length > 0 && directory.text.length > 0 && (root.batch || filename.text.length > 0); onClicked: root.submit(false) }
            PrimaryButton { objectName: "fileStart"; theme: root.theme; text: "立即开始"; enabled: !!root.tool.available && urls.text.trim().length > 0 && directory.text.length > 0 && (root.batch || filename.text.length > 0); onClicked: root.submit(true) }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
    }
}
