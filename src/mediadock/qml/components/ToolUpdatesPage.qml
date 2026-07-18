import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "toolUpdatesPage"
    required property var theme
    required property var service
    property bool preferencesReady: false

    Component.onCompleted: {
        startupCheck.checked = service.checkOnStartup
        autoInstallCheck.checked = service.autoInstall
        frequencyCombo.currentIndex = Math.max(0, frequencyCombo.values.indexOf(service.checkFrequency))
        channelCombo.currentIndex = Math.max(0, channelCombo.values.indexOf(service.ytDlpChannel))
        preferencesReady = true
    }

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
                    ? "将按 yt-dlp、Deno、FFmpeg 顺序通过 WinGet 更新，并在每项完成后验证版本。"
                    : "将通过 WinGet 更新此组件。MediaDock 不会静默获取管理员权限。"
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

        RowLayout {
            Layout.fillWidth: true
            CheckBox { id: startupCheck; text: "启动时检查组件更新"; onToggled: root.savePreferences() }
            CheckBox { id: autoInstallCheck; text: "自动安装更新（暂不启用）"; enabled: false; onToggled: root.savePreferences() }
            Text { text: "检查频率"; color: root.theme.muted; font.pixelSize: 12 }
            ComboBox {
                id: frequencyCombo
                property var values: ["daily", "weekly", "never"]
                model: ["每天", "每周", "从不"]
                onActivated: root.savePreferences()
            }
            Text { text: "yt-dlp 通道"; color: root.theme.muted; font.pixelSize: 12 }
            ComboBox {
                id: channelCombo
                property var values: ["keep", "stable", "nightly"]
                model: ["保持当前", "stable", "nightly"]
                enabled: false
                onActivated: root.savePreferences()
                ToolTip.visible: hovered
                ToolTip.text: "WinGet 更新保持包管理器当前通道；本版不自动切换 standalone/pip 通道。"
            }
        }

        ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth

            ColumnLayout {
                width: parent.width
                spacing: 10

                Repeater {
                    model: root.service.tools
                    delegate: Rectangle {
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: 146
                        radius: root.theme.radius
                        color: root.theme.background
                        border.width: 1
                        border.color: root.theme.border

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 6
                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: modelData.name; color: root.theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                                Text { text: modelData.statusLabel; color: modelData.status === "update_failed" ? root.theme.danger : modelData.status === "update_available" ? root.theme.warning : root.theme.muted; font.pixelSize: 12 }
                                Item { Layout.fillWidth: true }
                                PrimaryButton { theme: root.theme; compact: true; text: "检查更新"; enabled: !root.service.busy; onClicked: root.service.checkTool(modelData.key) }
                                PrimaryButton {
                                    theme: root.theme; compact: true; primary: true; text: "更新"
                                    enabled: !root.service.busy && modelData.canUpdate
                                    onClicked: { confirmDialog.updateAll = false; confirmDialog.toolKey = modelData.key; confirmDialog.open() }
                                }
                                PrimaryButton { theme: root.theme; compact: true; text: "打开目录"; enabled: modelData.canOpenDirectory; onClicked: root.service.openToolDirectory(modelData.key) }
                                PrimaryButton { theme: root.theme; compact: true; text: "重新检测"; enabled: !root.service.busy; onClicked: root.service.detectTool(modelData.key) }
                            }
                            Text { Layout.fillWidth: true; text: modelData.path || "未找到可执行文件"; color: root.theme.muted; font.pixelSize: 11; elide: Text.ElideMiddle }
                            Text { Layout.fillWidth: true; visible: !!modelData.secondaryPath; text: modelData.secondaryPath ? "ffprobe: " + modelData.secondaryPath + "  ·  " + modelData.secondaryVersion : ""; color: root.theme.muted; font.pixelSize: 10; elide: Text.ElideMiddle }
                            GridLayout {
                                Layout.fillWidth: true; columns: 6; columnSpacing: 8
                                Text { text: "当前版本"; color: root.theme.subtle; font.pixelSize: 10 }
                                Text { text: modelData.version; color: root.theme.text; font.pixelSize: 11 }
                                Text { text: "安装来源"; color: root.theme.subtle; font.pixelSize: 10 }
                                Text { text: modelData.installSourceLabel; color: root.theme.text; font.pixelSize: 11 }
                                Text { text: "最新版本"; color: root.theme.subtle; font.pixelSize: 10 }
                                Text { text: modelData.latestVersion; color: root.theme.text; font.pixelSize: 11 }
                                Text { text: "发布通道"; color: root.theme.subtle; font.pixelSize: 10 }
                                Text { text: modelData.channel; color: root.theme.text; font.pixelSize: 11 }
                                Text { text: "说明"; color: root.theme.subtle; font.pixelSize: 10 }
                                Text { Layout.columnSpan: 3; Layout.fillWidth: true; text: modelData.message; color: root.theme.muted; font.pixelSize: 11; elide: Text.ElideRight }
                            }
                            ProgressBar {
                                Layout.fillWidth: true
                                visible: modelData.status === "checking" || modelData.status === "updating"
                                indeterminate: modelData.progress <= 0
                                value: modelData.progress / 100
                            }
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 160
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
            }
        }
    }
}
