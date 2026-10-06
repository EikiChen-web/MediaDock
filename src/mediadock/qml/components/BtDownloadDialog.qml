import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    required property var theme
    required property var backend
    readonly property var controller: backend.btController
    modal: true
    title: "BT / 磁力"
    width: Math.min(850, parent.width - 36)
    height: Math.min(760, parent.height - 36)
    anchors.centerIn: parent
    closePolicy: Popup.CloseOnEscape
    background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: 12 }
    onClosed: controller.cancelPreview()
    onOpened: { if (!directory.text) directory.text = backend.currentDownloadDirectory }
    contentItem: ColumnLayout {
        spacing: 8
        Text { text: "BT 下载期间也可能上传分片；默认所选内容完成后停止分享。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        RowLayout {
            TextField { id: source; objectName: "btSource"; placeholderText: "本地 .torrent 路径或 magnet:?…"; Layout.fillWidth: true; enabled: !root.controller.busy; onTextChanged: { if (root.controller && root.controller.ready) root.controller.cancelPreview() } }
            PrimaryButton { theme: root.theme; compact: true; text: "打开 torrent"; enabled: !root.controller.busy; onClicked: { var path = root.controller.chooseTorrent(); if (path) source.text = path } }
        }
        ThemedComboBox { id: network; objectName: "btNetwork"; theme: root.theme; Layout.fillWidth: true; enabled: !root.controller.busy; model: ["本机演示（仅 loopback）", "我明确选择 BT 直连（可能向公网上传）"]; onCurrentIndexChanged: { if (root.controller && root.controller.ready) root.controller.cancelPreview() } }
        Text { text: "HTTP 代理设置不适用于 BT。BT 代理、DHT、PEX、局域网发现和 web seeds 未启用；不提供匿名性保证。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        RowLayout {
            PrimaryButton { objectName: "btReadMetadata"; theme: root.theme; text: "读取文件清单"; enabled: source.text.length > 0 && !root.controller.busy; onClicked: root.controller.readSource(source.text, network.currentIndex === 0 ? "loopback" : "direct") }
            PrimaryButton { theme: root.theme; text: "取消读取"; enabled: root.controller.busy; onClicked: root.controller.cancelPreview() }
            BusyIndicator { running: root.controller.busy; visible: running; Layout.preferredHeight: 28; Layout.preferredWidth: 28 }
        }
        Text { text: root.controller.message; textFormat: Text.PlainText; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: root.controller.previewDiagnostics.error_code || ""; visible: text.length > 0; textFormat: Text.PlainText; color: root.theme.muted; Layout.fillWidth: true }
        RowLayout {
            PrimaryButton { theme: root.theme; compact: true; text: "全选"; enabled: root.controller.ready; onClicked: root.controller.fileModel.selectAll(true) }
            PrimaryButton { theme: root.theme; compact: true; text: "全不选"; enabled: root.controller.ready; onClicked: root.controller.fileModel.selectAll(false) }
            Text { text: root.controller.selectedSummary; color: root.theme.muted }
        }
        ListView {
            id: files
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true; reuseItems: true
            model: root.controller.fileModel
            ScrollBar.vertical: ScrollBar {}
            delegate: CheckDelegate {
                width: files.width
                text: model.path + "  (" + model.bytes + " B)"
                checked: model.selected
                enabled: root.controller.ready
                onClicked: root.controller.fileModel.selectRow(index, checked)
                contentItem: Text { text: parent.text; textFormat: Text.PlainText; color: root.theme.text; elide: Text.ElideMiddle; verticalAlignment: Text.AlignVCenter; leftPadding: 32 }
            }
        }
        Text { text: "未选文件可能涉及跨文件分片与内部 partfile；不会作为已选结果交付。每个任务创建独占新目录。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        RowLayout {
            TextField { id: directory; objectName: "btDirectory"; Layout.fillWidth: true; placeholderText: "本机固定驱动器保存目录" }
            PrimaryButton { theme: root.theme; compact: true; text: "选择目录"; onClicked: { var path = root.backend.chooseDownloadDirectory(directory.text); if (path) directory.text = path } }
        }
        RowLayout {
            Text { text: "下载 / 上传限速（KiB/s，0 不限速）"; color: root.theme.text }
            SpinBox { id: down; from: 0; to: 1048576; editable: true }
            SpinBox { id: up; from: 0; to: 1048576; editable: true }
        }
        RowLayout {
            PrimaryButton { theme: root.theme; text: "加入队列"; enabled: root.controller.ready; onClicked: root.controller.enqueue(directory.text, false, down.value * 1024, up.value * 1024) }
            PrimaryButton { objectName: "btStart"; theme: root.theme; text: "开始"; enabled: root.controller.ready; onClicked: root.controller.enqueue(directory.text, true, down.value * 1024, up.value * 1024) }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
