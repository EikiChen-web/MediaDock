import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "toolUpdatesPage"
    required property var theme
    required property var service
    property var btComponent: null
    property var backend: null
    property bool preferencesReady: false
    readonly property var pathDraft: ({ytDlpPath: ytDlpPath.text, ffmpegPath: ffmpegPath.text, denoPath: denoPath.text})
    clip: true

    function load() {
        startupCheck.checked = service.checkOnStartup
        autoInstallCheck.checked = service.autoInstall
        frequencyCombo.currentIndex = Math.max(0, frequencyCombo.values.indexOf(service.checkFrequency))
        channelCombo.currentIndex = Math.max(0, channelCombo.values.indexOf(service.ytDlpChannel))
        if (backend) {
            ytDlpPath.text = backend.settings.ytDlpPath || ""
            ffmpegPath.text = backend.settings.ffmpegPath || ""
            denoPath.text = backend.settings.denoPath || ""
        }
        preferencesReady = true
    }
    Component.onCompleted: load()

    function savePreferences() {
        if (!preferencesReady)
            return
        service.savePreferences(
            startupCheck.checked,
            autoInstallCheck.checked,
            frequencyCombo.values[frequencyCombo.currentIndex],
            channelCombo.values[channelCombo.currentIndex]
        )
    }

    Popup {
        id: confirmDialog
        property string toolKey: ""
        property bool updateAll: false
        parent: Overlay.overlay
        width: Math.min(parent ? parent.width - 64 : 460, 460)
        height: 184
        x: parent ? (parent.width - width) / 2 : 0
        y: parent ? (parent.height - height) / 2 : 0
        modal: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        padding: 18
        background: Rectangle {
            color: root.theme.surface
            radius: root.theme.radiusLarge
            border.width: 1
            border.color: root.theme.border
        }
        contentItem: ColumnLayout {
            spacing: 14
            Text {
                text: confirmDialog.updateAll ? "确认更新全部" : "确认更新组件"
                color: root.theme.text
                font.pixelSize: 17
                font.weight: Font.DemiBold
            }
            Text {
                id: confirmText
                Layout.fillWidth: true
                text: confirmDialog.updateAll
                    ? "将按组件顺序下载、校验并安全替换 MediaDock 工具；失败时会恢复旧文件。"
                    : "将下载并校验此 MediaDock 工具，然后安全替换旧文件；失败时会恢复旧文件。"
                color: root.theme.text
                wrapMode: Text.Wrap
            }
            Item { Layout.fillHeight: true }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                PrimaryButton { theme: root.theme; text: "取消"; onClicked: confirmDialog.close() }
                PrimaryButton {
                    theme: root.theme
                    primary: true
                    text: "确认更新"
                    onClicked: {
                        confirmDialog.close()
                        confirmDialog.updateAll
                            ? root.service.updateAll()
                            : root.service.updateTool(confirmDialog.toolKey)
                    }
                }
            }
        }
    }

    ColumnLayout {
        id: toolUpdatesLayout
        objectName: "toolUpdatesLayout"
        anchors.fill: parent
        anchors.margins: 22
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            Text { text: "工具与更新"; color: root.theme.text; font.pixelSize: 17; font.weight: Font.DemiBold }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "检查全部"; enabled: !root.service.busy; onClicked: root.service.detectAll() }
            PrimaryButton {
                theme: root.theme
                primary: true
                text: "更新全部"
                enabled: !root.service.busy && root.service.availableUpdateCount > 0
                onClicked: { confirmDialog.updateAll = true; confirmDialog.toolKey = ""; confirmDialog.open() }
            }
        }

        Text {
            Layout.fillWidth: true
            text: root.service.checkSummary
            visible: text.length > 0
            color: root.theme.muted
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
        }

        GridLayout {
            id: toolUpdatePreferences
            objectName: "toolUpdatePreferences"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            columns: width >= 660 ? 4 : 2
            columnSpacing: 12
            rowSpacing: 8

            CheckBox {
                id: startupCheck
                objectName: "toolStartupCheck"
                Layout.fillWidth: true
                text: "启动时检查组件更新"
                font.pixelSize: 12
                enabled: true
                ToolTip.visible: hovered
                ToolTip.text: "启动后在后台检查受支持组件的 stable 更新"
                onToggled: {
                    if (!checked) autoInstallCheck.checked = false
                }
            }

            CheckBox {
                id: autoInstallCheck
                objectName: "toolAutoInstallCheck"
                Layout.fillWidth: true
                text: "自动安装更新"
                font.pixelSize: 12
                enabled: true
                ToolTip.visible: hovered
                ToolTip.text: "仅自动安装支持在线更新的应用内组件；任务使用中时跳过"
                onToggled: {
                    if (checked) startupCheck.checked = true
                }
            }

            RowLayout {
                id: frequencyGroup
                visible: false
                objectName: "toolFrequencyGroup"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 6
                Text { text: "检查频率"; color: root.theme.muted; font.pixelSize: 12 }
                ThemedComboBox {
                    id: frequencyCombo
                    theme: root.theme
                    objectName: "toolFrequencyCombo"
                    Layout.minimumWidth: 88
                    Layout.preferredWidth: 104
                    Layout.fillWidth: true
                    property var values: ["daily", "weekly", "never"]
                    model: ["每天", "每周", "从不"]
                }
            }

            RowLayout {
                id: channelGroup
                objectName: "toolChannelGroup"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 6
                Text { text: "yt-dlp 通道"; color: root.theme.muted; font.pixelSize: 12 }
                ThemedComboBox {
                    id: channelCombo
                    theme: root.theme
                    objectName: "toolChannelCombo"
                    Layout.minimumWidth: 112
                    Layout.preferredWidth: 128
                    Layout.fillWidth: true
                    property var values: ["keep", "stable", "nightly"]
                    model: ["保持当前", "stable", "nightly"]
                    enabled: false
                    ToolTip.visible: hovered
                    ToolTip.text: "在线检查仅支持 yt-dlp stable；暂不支持 nightly。工具来源保持不变。"
                }
            }
        }

        PrimaryButton { objectName: "toolPreferencesSave"; theme: root.theme; text: "保存更新偏好"; onClicked: root.savePreferences() }
        ScrollView {
            id: toolUpdatesScroll
            objectName: "toolUpdatesScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumWidth: 0
            Layout.minimumHeight: 0
            clip: true
            contentWidth: availableWidth
            bottomPadding: 18
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            ColumnLayout {
                id: toolUpdatesContent
                objectName: "toolUpdatesContent"
                width: toolUpdatesScroll.availableWidth
                spacing: 12

                Text {
                    objectName: "btComponentSummary"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    visible: root.btComponent !== null
                    text: root.btComponent ? "BT Host " + root.btComponent.host_version + " / libtorrent " + root.btComponent.libtorrent
                        + " · " + root.btComponent.source + " · " + root.btComponent.state + " · 不支持在线更新" : ""
                    color: root.theme.muted
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                }

                Repeater {
                    model: root.service.tools
                    delegate: Rectangle {
                        id: toolCard
                        required property var modelData
                        objectName: "toolCard_" + modelData.key
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Layout.minimumHeight: 204
                        Layout.preferredHeight: 204
                        Layout.maximumHeight: 204
                        implicitHeight: 204
                        radius: root.theme.radius
                        color: root.theme.background
                        border.width: 1
                        border.color: root.theme.border

                        ColumnLayout {
                            id: cardContent
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 6

                            RowLayout {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                Text { text: modelData.name; color: root.theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                                Item { Layout.fillWidth: true }
                                Text {
                                    text: modelData.statusLabel
                                    color: modelData.status === "update_failed" ? root.theme.danger : modelData.status === "update_available" ? root.theme.warning : root.theme.muted
                                    font.pixelSize: 12
                                }
                            }

                            GridLayout {
                                objectName: "toolActions_" + modelData.key
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                columns: width >= 400 ? 4 : 2
                                columnSpacing: 6
                                rowSpacing: 6

                                PrimaryButton { Layout.fillWidth: true; theme: root.theme; compact: true; text: "检查更新"; enabled: !root.service.busy; onClicked: root.service.checkTool(modelData.key) }
                                PrimaryButton {
                                    Layout.fillWidth: true
                                    theme: root.theme; compact: true; primary: true; text: modelData.updateButtonLabel || "更新"
                                    enabled: !root.service.busy && modelData.canUpdate
                                    onClicked: { confirmDialog.updateAll = false; confirmDialog.toolKey = modelData.key; confirmDialog.open() }
                                }
                                PrimaryButton { Layout.fillWidth: true; theme: root.theme; compact: true; text: "打开目录"; enabled: modelData.canOpenDirectory; onClicked: root.service.openToolDirectory(modelData.key) }
                                PrimaryButton { Layout.fillWidth: true; theme: root.theme; compact: true; text: "重新检测"; enabled: !root.service.busy; onClicked: root.service.detectTool(modelData.key) }
                            }

                            Text {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: modelData.path || "未找到可执行文件"
                                color: root.theme.muted
                                font.pixelSize: 11
                                maximumLineCount: 1
                                elide: Text.ElideMiddle
                            }
                            Text {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: modelData.secondaryPath ? "ffprobe: " + modelData.secondaryPath + "  ·  " + modelData.secondaryVersion : " "
                                opacity: modelData.secondaryPath ? 1 : 0
                                color: root.theme.muted
                                font.pixelSize: 10
                                maximumLineCount: 1
                                elide: Text.ElideMiddle
                            }

                            GridLayout {
                                id: metadataGrid
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                columns: width >= 400 ? 4 : 2
                                columnSpacing: 12
                                rowSpacing: 4

                                ColumnLayout {
                                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 1
                                    Text { text: "当前版本"; color: root.theme.subtle; font.pixelSize: 10 }
                                    Text { Layout.fillWidth: true; text: modelData.version; color: root.theme.text; font.pixelSize: 11; elide: Text.ElideRight }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 1
                                    Text { text: "工具来源"; color: root.theme.subtle; font.pixelSize: 10 }
                                    Text { Layout.fillWidth: true; text: modelData.sourceLabel || "来源未知"; color: root.theme.text; font.pixelSize: 11; elide: Text.ElideRight }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 1
                                    Text { text: "最新版本"; color: root.theme.subtle; font.pixelSize: 10 }
                                    Text { Layout.fillWidth: true; text: modelData.latestVersion; color: root.theme.text; font.pixelSize: 11; elide: Text.ElideRight }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 1
                                    Text { text: "发布通道"; color: root.theme.subtle; font.pixelSize: 10 }
                                    Text { Layout.fillWidth: true; text: modelData.channel; color: root.theme.text; font.pixelSize: 11; elide: Text.ElideRight }
                                }
                            }

                            Item {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                Layout.minimumHeight: 32
                                Layout.preferredHeight: 32
                                Layout.maximumHeight: 32
                                implicitHeight: 32
                                clip: true
                                Text {
                                    anchors.fill: parent
                                    text: "说明  " + (modelData.message || "—")
                                    color: root.theme.muted
                                    font.pixelSize: 11
                                    wrapMode: Text.Wrap
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                }
                            }

                            Item {
                                objectName: "toolProgressArea_" + modelData.key
                                Layout.fillWidth: true
                                Layout.minimumHeight: 6
                                Layout.preferredHeight: 6
                                Layout.maximumHeight: 6
                                clip: true
                                ProgressBar {
                                    objectName: "toolProgress_" + modelData.key
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    height: 4
                                    opacity: root.service.busy && (modelData.status === "checking" || modelData.status === "updating") ? 1 : 0
                                    indeterminate: opacity > 0 && modelData.progress <= 0
                                    value: modelData.progress / 100
                                }
                            }
                        }
                    }
                }

                Rectangle {
                    objectName: "toolUpdateLogCard"
                    Layout.fillWidth: true
                    Layout.minimumHeight: 160
                    Layout.preferredHeight: 176
                    implicitHeight: 176
                    radius: root.theme.radius
                    color: root.theme.background
                    border.width: 1
                    border.color: root.theme.border
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 10
                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "更新日志"; color: root.theme.text; font.weight: Font.DemiBold }
                            Item { Layout.fillWidth: true }
                            PrimaryButton { theme: root.theme; compact: true; text: "清空"; onClicked: root.service.clearLog() }
                        }
                        ScrollView {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            TextArea {
                                text: root.service.logText
                                readOnly: true
                                selectByMouse: true
                                wrapMode: TextEdit.NoWrap
                                color: root.theme.muted
                                font.family: "Cascadia Mono"
                                font.pixelSize: 10
                                background: Rectangle { color: "transparent" }
                            }
                        }
                    }
                }

                ColumnLayout {
                    visible: root.backend !== null; Layout.fillWidth: true
                    LabeledField { id: ytDlpPath; theme: root.theme; label: "yt-dlp 路径"; Layout.fillWidth: true }
                    LabeledField { id: ffmpegPath; theme: root.theme; label: "FFmpeg 路径"; Layout.fillWidth: true }
                    LabeledField { id: denoPath; theme: root.theme; label: "Deno 路径"; Layout.fillWidth: true }
                    Text { text: root.backend ? root.backend.toolStatusText : ""; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.WrapAnywhere; Layout.fillWidth: true }
                    Text { text: root.backend ? root.backend.diagnosticsSummary : ""; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    PrimaryButton { theme: root.theme; text: "重新检测"; onClicked: root.backend.runDiagnostics() }
                }
                Item {
                    objectName: "toolUpdatesBottomPadding"
                    Layout.fillWidth: true
                    Layout.minimumHeight: 8
                    Layout.preferredHeight: 8
                }
            }
        }
    }
}
