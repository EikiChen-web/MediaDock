import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    required property var theme
    required property var backend
    readonly property var controller: backend.btController
    property bool batchExpanded: false
    Component.onCompleted: { if (!directory.text) directory.text = backend.currentDownloadDirectory }
    ColumnLayout {
        anchors.fill: parent
        spacing: 8
        ScrollView {
            id: importScroll; objectName: "btImportScroll"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; contentWidth: availableWidth
            ColumnLayout {
                width: importScroll.availableWidth - 14; height: implicitHeight; spacing: 8
        Text { text: "BT 下载期间也可能上传分片；默认所选内容完成后停止分享。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        RowLayout {
            TextField { id: source; objectName: "btSource"; Accessible.name: "BT 输入"; placeholderText: "本地 .torrent、种子 URL 或 magnet:?…"; Layout.fillWidth: true; enabled: root.backend.btImports.inputEditable; selectByMouse: true; onTextChanged: { publicMagnet.checked = false; discloseMagnet.checked = false; root.backend.btImports.previewInputChanged(text) } onAccepted: root.backend.btImports.submitPreviewInput(text, supplements.text, publicMagnet.checked, discloseMagnet.checked) }
            PrimaryButton { objectName: "btChooseTorrent"; theme: root.theme; compact: true; text: "打开 torrent"; enabled: root.backend.btImports.inputEditable; onClicked: { var path = root.controller.chooseTorrent(); if (path) { source.text = path; root.backend.btImports.submitPreviewInput(path, "", false, false) } } }
        }
        RowLayout {
            Text { text: "当前 BT 默认 profile：" + ({loopback: "Loopback", direct: "Direct", socks5: "SOCKS5"})[root.controller.networkProfile.mode]; color: root.theme.text; Layout.fillWidth: true }
            PrimaryButton { objectName: "btGlobalSettingsLink"; theme: root.theme; text: "查看全局 BT 设置"; onClicked: root.backend.openSettings("bt") }
        }
        RowLayout {
            PrimaryButton { objectName: "btReadMetadata"; theme: root.theme; text: "重新读取 / 重试"; enabled: source.text.length > 0 && !root.controller.busy && !root.backend.btImports.busy; onClicked: root.backend.btImports.submitPreviewInput(source.text, supplements.text, publicMagnet.checked, discloseMagnet.checked) }
            PrimaryButton { objectName: "btCancelPreview"; theme: root.theme; text: "取消 / 关闭预览"; enabled: root.controller.ready || root.controller.busy || root.backend.btImports.inputStatus.length > 0 || root.backend.btImports.busy; onClicked: root.backend.btImports.cancelInputPreview() }
            BusyIndicator { objectName: "btPreviewBusy"; running: root.backend.btImports.inputStatus.length > 0; visible: running; Layout.preferredHeight: 28; Layout.preferredWidth: 28 }
            PrimaryButton { theme: root.theme; compact: true; text: "批量导入"; onClicked: root.batchExpanded = !root.batchExpanded }
        }
        ColumnLayout {
            visible: /^magnet:/.test(source.text) && !root.controller.ready; Layout.fillWidth: true
            TextArea { id: supplements; Layout.fillWidth: true; Layout.preferredHeight: 48; placeholderText: "可选：本次 Magnet 补充 Tracker（一行一个）"; wrapMode: Text.Wrap; enabled: !root.controller.busy }
            Flow {
                Layout.fillWidth: true; spacing: 4
                CheckBox { id: publicMagnet; text: "我声明此 Magnet 为公开资源"; enabled: !root.controller.busy }
                CheckBox { id: discloseMagnet; text: "确认将内容身份发送给补充 Tracker"; enabled: !root.controller.busy }
            }
            Text { text: "未知 Magnet 不自动套用模板；发现 private 后停止后续补充，已发生的披露无法撤销。"; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        }
        ColumnLayout {
            id: batch; visible: root.batchExpanded || root.backend.btImports.entries.length > 0; Layout.fillWidth: true
            TextArea { id: batchInput; Layout.fillWidth: true; Layout.preferredHeight: 60; placeholderText: "多行文本中的 Magnet / 种子 URL"; wrapMode: Text.Wrap }
            RowLayout {
                CheckBox { id: explicitUrls; text: "按种子 URL 导入（含无后缀链接）" }
                PrimaryButton { theme: root.theme; compact: true; text: "提取并读取"; enabled: !root.controller.busy; onClicked: root.backend.btImports.importText(batchInput.text, explicitUrls.checked) }
                PrimaryButton { theme: root.theme; compact: true; text: "取消批次"; onClicked: root.backend.btImports.cancelBatch() }
            }
            ListView {
                id: imports; Layout.fillWidth: true; Layout.preferredHeight: 80; clip: true; reuseItems: true
                model: root.backend.btImports.entries
                ScrollBar.vertical: ScrollBar {}
                delegate: ItemDelegate {
                    required property var modelData
                    width: imports.width; height: 30
                    enabled: modelData.state === "ready" && !root.backend.btImports.busy
                    onClicked: root.backend.btImports.selectEntry(modelData.id)
                    contentItem: Text { text: modelData.label + " · " + (modelData.name || modelData.state) + " " + modelData.error; textFormat: Text.PlainText; color: root.theme.text; elide: Text.ElideMiddle }
                }
            }
            Text { text: root.backend.btImports.message; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        }
        Text { objectName: "btPreviewStatus"; Accessible.role: Accessible.StaticText; Accessible.name: text; text: root.backend.btImports.inputStatus || root.backend.btImports.inputError || root.controller.message; textFormat: Text.PlainText; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: root.controller.previewDiagnostics.error_code || ""; visible: text.length > 0; textFormat: Text.PlainText; color: root.theme.muted; Layout.fillWidth: true }
        RowLayout {
            PrimaryButton { theme: root.theme; compact: true; text: "全选"; enabled: root.controller.ready; onClicked: root.controller.fileModel.selectAll(true) }
            PrimaryButton { theme: root.theme; compact: true; text: "全不选"; enabled: root.controller.ready; onClicked: root.controller.fileModel.selectAll(false) }
            Text { text: root.controller.selectedSummary; color: root.theme.muted }
        }
        ListView {
            id: files
            objectName: "btPreviewFiles"
            Layout.fillWidth: true; Layout.preferredHeight: 200; Layout.minimumHeight: 120; clip: true; reuseItems: true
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
            TextField { id: directory; objectName: "btDirectory"; Accessible.name: "BT 保存目录"; Layout.fillWidth: true; placeholderText: "本机固定驱动器保存目录" }
            PrimaryButton { theme: root.theme; compact: true; text: "选择目录"; onClicked: { var path = root.backend.chooseDownloadDirectory(directory.text); if (path) directory.text = path } }
        }
        RowLayout {
            Text { text: "下载 / 上传限速（KiB/s，0 不限速）"; color: root.theme.text }
            SpinBox { id: down; from: 0; to: 1048576; editable: true }
            SpinBox { id: up; from: 0; to: 1048576; editable: true }
        }
            }
        }
        RowLayout {
            PrimaryButton { objectName: "btEnqueue"; theme: root.theme; text: "加入队列"; enabled: root.controller.ready; onClicked: root.controller.enqueue(directory.text, false, down.value * 1024, up.value * 1024) }
            PrimaryButton { objectName: "btStart"; theme: root.theme; text: "开始"; enabled: root.controller.ready; onClicked: root.controller.enqueue(directory.text, true, down.value * 1024, up.value * 1024) }
            Item { Layout.fillWidth: true }
        }
    }
}
