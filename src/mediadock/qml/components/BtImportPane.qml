import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    required property var theme
    required property var backend
    readonly property var controller: backend.btController
    property bool directoryEdited: false
    property bool batchExpanded: false
    property alias sourceText: source.text
    signal submissionStarted(string operationId)
    function submit(start) {
        if (root.controller.enqueue(directory.text, start, 0, 0, btExclusiveLayout.checked))
            submissionStarted(root.controller.submission.operation_id)
    }
    Component.onCompleted: directory.text = backend.btDownloadDirectory
    Connections {
        target: root.backend
        function onStateChanged() { if (!root.directoryEdited) directory.text = root.backend.btDownloadDirectory }
    }
    ColumnLayout {
        anchors.fill: parent; spacing: 4
        RowLayout {
            Layout.fillWidth: true
            TextField {
                id: source; objectName: "btSource"; Accessible.name: "BT 输入"
                Layout.fillWidth: true; implicitHeight: 32; placeholderText: "本地 .torrent、种子 URL 或 magnet:?…"
                enabled: root.backend.btImports.inputEditable; selectByMouse: true
                onTextChanged: { publicMagnet.checked = false; discloseMagnet.checked = false; root.backend.btImports.previewInputChanged(text) }
                onAccepted: root.backend.btImports.submitPreviewInput(text, supplements.text, publicMagnet.checked, discloseMagnet.checked)
            }
            PrimaryButton { objectName: "btChooseTorrent"; theme: root.theme; compact: true; text: "打开 torrent"; enabled: root.backend.btImports.inputEditable; onClicked: { var path = root.controller.chooseTorrent(); if (path) { source.text = path; root.backend.btImports.submitPreviewInput(path, "", false, false) } } }
            PrimaryButton { objectName: "btReadMetadata"; theme: root.theme; compact: true; text: "重新读取 / 重试"; enabled: source.text.length > 0 && !root.controller.busy && !root.backend.btImports.busy; onClicked: root.backend.btImports.submitPreviewInput(source.text, supplements.text, publicMagnet.checked, discloseMagnet.checked) }
            PrimaryButton { objectName: "btCancelPreview"; theme: root.theme; compact: true; text: "取消"; enabled: root.controller.ready || root.controller.busy || root.backend.btImports.inputStatus.length > 0 || root.backend.btImports.busy; onClicked: root.backend.btImports.cancelInputPreview() }
        }
        RowLayout {
            BusyIndicator { objectName: "btPreviewBusy"; running: root.controller.busy || root.backend.btImports.busy || root.backend.btImports.inputStatus.indexOf("正在") === 0; visible: running; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
            PrimaryButton { objectName: "btSelectAll"; theme: root.theme; compact: true; text: "全选"; enabled: root.controller.ready; onClicked: root.controller.fileModel.selectAll(true) }
            PrimaryButton { objectName: "btSelectNone"; theme: root.theme; compact: true; text: "全不选"; enabled: root.controller.ready; onClicked: root.controller.fileModel.selectAll(false) }
            Text { objectName: "btSelectionSummary"; Accessible.role: Accessible.StaticText; Accessible.name: text; Layout.fillWidth: true; text: root.controller.selectedSummary; color: root.theme.text; font.pixelSize: 12; elide: Text.ElideRight }
            Text { text: ({loopback: "Loopback", direct: "Direct", socks5: "SOCKS5 TCP"})[root.controller.networkProfile.mode]; color: root.theme.muted; font.pixelSize: 12 }
            PrimaryButton { objectName: "btGlobalSettingsLink"; theme: root.theme; compact: true; text: "BT 设置"; Accessible.name: "查看全局 BT 设置"; onClicked: root.backend.openSettings("bt") }
            PrimaryButton { theme: root.theme; compact: true; text: "批量"; onClicked: { root.batchExpanded = true; batchDialog.open() } }
            PrimaryButton { visible: /^magnet:/.test(source.text) && !root.controller.ready; theme: root.theme; compact: true; text: "本次公共来源"; onClicked: supplementDialog.open() }
        }
        Text {
            id: previewStatus; objectName: "btPreviewStatus"; Accessible.role: Accessible.StaticText; Accessible.name: text
            text: root.backend.btImports.inputStatus || root.backend.btImports.inputError || root.controller.message
            textFormat: Text.PlainText; color: root.theme.muted; font.pixelSize: 12; Layout.fillWidth: true; elide: Text.ElideRight
            HoverHandler { id: statusHover }
            ToolTip.visible: statusHover.hovered; ToolTip.text: previewStatus.text
        }
        ListView {
            id: files; objectName: "btPreviewFiles"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 40
            clip: true; reuseItems: true; boundsBehavior: Flickable.StopAtBounds
            model: root.controller.fileModel
            ScrollBar.vertical: ScrollBar {}
            delegate: Item {
                id: row; required property var model
                width: files.width - 14; height: 32
                readonly property string key: model.nodeKey
                readonly property int generation: model.treeGeneration
                RowLayout {
                    anchors.fill: parent; spacing: 4
                    CheckBox {
                        objectName: "btFileCheck"; Accessible.name: row.model.path
                        tristate: true; checkState: row.model.checkState; enabled: root.controller.ready
                        nextCheckState: function() { return checkState === Qt.Checked ? Qt.Unchecked : Qt.Checked }
                        onClicked: root.controller.fileModel.selectNode(row.key, checkState === Qt.Checked, row.generation)
                        Layout.preferredWidth: 28; Layout.preferredHeight: 28
                    }
                    Item { Layout.preferredWidth: Math.min(row.model.depth, 16) * 12 }
                    ToolButton {
                        objectName: "btExpandNode"; text: row.model.directory ? (row.model.expanded ? "▾" : "▸") : ""
                        Accessible.name: (row.model.expanded ? "折叠 " : "展开 ") + row.model.path
                        enabled: row.model.directory; Layout.preferredWidth: 24; Layout.preferredHeight: 28
                        onClicked: root.controller.fileModel.toggleExpanded(row.key, row.generation)
                    }
                    Text { text: row.model.directory ? "▣" : "▤"; color: root.theme.accent; font.pixelSize: 17; Layout.preferredWidth: 20 }
                    Text {
                        Layout.fillWidth: true; text: row.model.basename; textFormat: Text.PlainText; color: root.theme.text; elide: Text.ElideRight
                        HoverHandler { id: nameHover }
                        ToolTip.visible: nameHover.hovered; ToolTip.text: row.model.path + " · " + row.model.bytes + " 字节"
                    }
                    Text { text: row.model.kindText; color: root.theme.muted; Layout.preferredWidth: 64; elide: Text.ElideRight; font.pixelSize: 11 }
                    Text { text: row.model.sizeText; color: root.theme.muted; Layout.preferredWidth: 78; horizontalAlignment: Text.AlignRight; font.pixelSize: 12 }
                }
            }
        }
        GridLayout {
            id: actions; objectName: "btImportActionBar"; Layout.fillWidth: true; columns: root.width < 720 ? 1 : 2; rowSpacing: 4; columnSpacing: 8
            RowLayout {
                Layout.fillWidth: true
                TextField { id: directory; objectName: "btDirectory"; Accessible.name: "BT 保存目录"; Layout.fillWidth: true; implicitHeight: 32; placeholderText: "本次保存目录"; selectByMouse: true; onTextEdited: root.directoryEdited = true }
                PrimaryButton { objectName: "btBrowseDirectory"; theme: root.theme; compact: true; text: "浏览"; onClicked: { var path = root.backend.chooseDownloadDirectory(directory.text); if (path) { root.directoryEdited = true; directory.text = path } } }
                DownloadDirectoryMenu { theme: root.theme; backend: root.backend; kind: "bt"; defaultDirectory: backend.btDownloadDirectory; onSelected: path => { root.directoryEdited = true; directory.text = path } }
            }
            RowLayout {
                PrimaryButton { objectName: "btEnqueue"; theme: root.theme; compact: true; text: "仅加入队列"; enabled: root.controller.ready; onClicked: root.submit(false) }
                PrimaryButton { objectName: "btStart"; theme: root.theme; compact: true; primary: true; text: "下载"; enabled: root.controller.ready; onClicked: root.submit(true) }
            }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            CheckBox {
                id: btExclusiveLayout; objectName: "btExclusiveLayout"
                text: "使用独立任务目录 (UUID)"; checked: false
                font.pixelSize: 11
            }
            Text {
                objectName: "btTargetPreview"; Layout.fillWidth: true
                readonly property var previewInfo: root.controller.ready ? root.controller.previewTarget(directory.text, btExclusiveLayout.checked) : ({})
                text: previewInfo.display_path ? ((previewInfo.fallback ? "多根目录自动使用独立目录 → " : "目标位置：") + previewInfo.display_path) : ""
                color: previewInfo.fallback ? root.theme.warning : root.theme.muted
                font.pixelSize: 11; elide: Text.ElideMiddle; textFormat: Text.PlainText
            }
        }
        Text { objectName: "btSubmissionStatus"; Accessible.role: Accessible.StaticText; Accessible.name: text; text: root.controller.submission.result === "FAIL" || root.controller.submission.phase === "workspace_visible" ? root.controller.message : "仅预览不下载内容；BT 下载期间可能上传，默认完成后自动做种（可在设置调整）。"; textFormat: Text.PlainText; color: root.theme.text; font.pixelSize: 11; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight; Layout.fillWidth: true }
    }
    Dialog {
        id: supplementDialog; title: "本次 Magnet 公共来源"; modal: true; anchors.centerIn: Overlay.overlay
        width: Math.min(660, root.Window.window ? root.Window.window.width - 40 : 660)
        contentItem: ColumnLayout {
            TextArea { id: supplements; Layout.fillWidth: true; Layout.preferredHeight: 80; placeholderText: "本次补充 Tracker，一行一个"; wrapMode: Text.Wrap; enabled: !root.controller.busy }
            CheckBox { id: publicMagnet; text: "我声明此 Magnet 为公开资源"; enabled: !root.controller.busy }
            CheckBox { id: discloseMagnet; text: "确认将内容身份发送给本次补充 Tracker"; enabled: !root.controller.busy }
            Text { text: "未知 Magnet 不自动套用模板；确认 private 后停止公共来源。已经发生的身份披露无法撤销。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "本次确认并读取"; onClicked: { root.backend.btImports.submitPreviewInput(source.text, supplements.text, publicMagnet.checked, discloseMagnet.checked); supplementDialog.close() } }
        }
    }
    Dialog {
        id: batchDialog; title: "批量导入"; modal: true; anchors.centerIn: Overlay.overlay
        width: Math.min(680, root.Window.window ? root.Window.window.width - 40 : 680); height: Math.min(460, root.Window.window ? root.Window.window.height - 40 : 460)
        onClosed: root.batchExpanded = false
        contentItem: ColumnLayout {
            TextArea { id: batchInput; Layout.fillWidth: true; Layout.preferredHeight: 60; placeholderText: "多行 Magnet / 种子 URL"; wrapMode: Text.Wrap }
            RowLayout {
                CheckBox { id: explicitUrls; text: "按种子 URL 导入" }
                PrimaryButton { theme: root.theme; compact: true; text: "提取并读取"; enabled: !root.controller.busy; onClicked: root.backend.btImports.importText(batchInput.text, explicitUrls.checked) }
                PrimaryButton { theme: root.theme; compact: true; text: "取消批次"; onClicked: root.backend.btImports.cancelBatch() }
            }
            ListView {
                id: imports; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; reuseItems: true
                model: root.backend.btImports.entries; ScrollBar.vertical: ScrollBar {}
                delegate: ItemDelegate {
                    required property var modelData; width: imports.width; height: 32
                    enabled: modelData.state === "ready" && !root.backend.btImports.busy
                    onClicked: { root.backend.btImports.selectEntry(modelData.id); batchDialog.close() }
                    contentItem: Text { text: modelData.label + " · " + (modelData.name || modelData.state) + " " + modelData.error; textFormat: Text.PlainText; color: root.theme.text; elide: Text.ElideMiddle }
                }
            }
            Text { text: root.backend.btImports.message; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        }
    }
}
