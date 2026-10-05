import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    objectName: "fileDownloadDialog"
    required property var backend
    required property var theme
    width: Math.min(parent ? parent.width - 32 : 660, 660)
    height: Math.min(parent ? parent.height - 32 : 680, 680)
    modal: true
    padding: 20
    closePolicy: Popup.CloseOnEscape
    background: Rectangle { color: root.theme.surface; radius: root.theme.radiusLarge; border.color: root.theme.border }
    readonly property bool batch: urls.text.trim().split(/\n+/).length > 1
    onOpened: { if (!directory.text) directory.text = backend.currentDownloadDirectory }
    contentItem: ColumnLayout {
        spacing: 10
        Text { text: "普通文件下载"; color: root.theme.text; font.pixelSize: 19; font.bold: true }
        Text { Layout.fillWidth: true; text: "公共 HTTP/HTTPS GET 直链；每行一个独立文件，最多 20 个。"; color: root.theme.muted; wrapMode: Text.Wrap }
        ScrollView {
            Layout.fillWidth: true; Layout.preferredHeight: 110
            TextArea {
                id: urls; objectName: "fileDownloadUrls"; placeholderText: "https://example.org/file.zip"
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
            ComboBox { id: connections; model: ["1", "4", "8"]; currentIndex: 1 }
            ComboBox { id: route; model: ["直连", "使用配置的 HTTP 代理"] }
        }
        Text { Layout.fillWidth: true; text: "已存在的目标不会覆盖。暂停后保留断点；服务器无法可靠续传时会停止并保留工作文件。"; color: root.theme.muted; wrapMode: Text.Wrap }
        Item { Layout.fillHeight: true }
        RowLayout {
            Layout.fillWidth: true
            PrimaryButton { theme: root.theme; text: "加入队列"; enabled: urls.text.trim().length > 0 && (root.batch || filename.text.length > 0); onClicked: { if (root.backend.addFileDownloads(urls.text, directory.text, filename.text, Number(connections.currentText), route.currentIndex === 1, false)) root.close() } }
            PrimaryButton { theme: root.theme; text: "开始"; enabled: urls.text.trim().length > 0 && (root.batch || filename.text.length > 0); onClicked: { if (root.backend.addFileDownloads(urls.text, directory.text, filename.text, Number(connections.currentText), route.currentIndex === 1, true)) root.close() } }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
