import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    required property var theme
    required property var backend
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(parent ? parent.width - 64 : 900, 920)
    height: Math.min(parent ? parent.height - 64 : 700, 720)
    modal: true
    closePolicy: Popup.CloseOnEscape
    padding: 0

    property var draft: ({})
    ConcurrencyDialog { id: queueDialog; parent: root.parent; theme: root.theme; backend: root.backend; onClosed: concurrency.value = backend.concurrencySettings.shared }

    onOpened: {
        var s = backend.settings || {}
        directoryField.text = s.downloadDirectory || "G:\\YouTube"
        qualityCombo.currentIndex = Math.max(0, qualityCombo.model.indexOf(s.defaultQuality || "原始最高"))
        containerCombo.currentIndex = Math.max(0, containerCombo.model.indexOf((s.defaultContainer || "mkv").toUpperCase()))
        themeCombo.currentIndex = Math.max(0, themeCombo.values.indexOf(s.theme || "dark"))
        completionCombo.currentIndex = Math.max(0, completionCombo.values.indexOf(s.completionAction || "none"))
        notificationCheck.checked = s.showNotifications !== false
        awakeCheck.checked = s.keepAwake === true
        restoreCheck.checked = s.restoreTasks !== false
        proxyField.text = s.proxyUrl || ""
        genericRoute.currentIndex = Math.max(0, genericRoute.values.indexOf(s.defaultRoute || "proxy"))
        timeoutField.value = s.socketTimeout || 60
        retriesField.value = s.retries === undefined ? 5 : s.retries
        sleepMin.value = s.sleepMin === undefined || s.sleepMin === null ? 8 : s.sleepMin
        sleepMax.value = s.sleepMax === undefined || s.sleepMax === null ? 15 : s.sleepMax
        fragmentRetries.value = s.fragmentRetries === undefined ? 10 : s.fragmentRetries
        ytCookie.currentIndex = Math.max(0, ytCookie.values.indexOf(s.youtubeCookie || "firefox"))
        biliCookie.currentIndex = Math.max(0, biliCookie.values.indexOf(s.bilibiliCookie || "none"))
        genericCookie.currentIndex = Math.max(0, genericCookie.values.indexOf(s.genericCookie || "none"))
        cookieFile.text = s.cookieFile || ""
        ytDlpPath.text = s.ytDlpPath || ""
        ffmpegPath.text = s.ffmpegPath || ""
        denoPath.text = s.denoPath || ""
        archivePath.text = s.archiveDirectory || ""
        concurrency.value = s.maxConcurrent || 1
        fragmentConcurrency.value = s.fragmentConcurrent || 1
        customArgs.text = s.customArgs || ""
    }

    background: Rectangle {
        color: theme.surface
        radius: theme.radiusLarge
        border.width: 1
        border.color: theme.border
    }

    contentItem: ColumnLayout {
        spacing: 0
        clip: true

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 68
            Layout.leftMargin: 22
            Layout.rightMargin: 16
            Text { text: "设置"; color: theme.text; font.pixelSize: 20; font.weight: Font.DemiBold }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; compact: true; text: "关闭"; onClicked: root.close() }
        }

        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: theme.border }

        RowLayout {
            id: settingsBody
            objectName: "settingsBody"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            spacing: 0
            clip: true

            ListView {
                id: nav
                objectName: "settingsNavigation"
                Layout.minimumWidth: 172
                Layout.preferredWidth: 172
                Layout.maximumWidth: 172
                Layout.fillHeight: true
                clip: true
                currentIndex: 0
                model: ["常规", "网络", "Cookie", "高级", "工具与更新", "下载 / 队列"]
                Rectangle { anchors.fill: parent; z: -1; color: root.theme.background }
                delegate: ItemDelegate {
                    id: navDelegate
                    required property string modelData
                    required property int index
                    width: ListView.view.width
                    height: 48
                    text: modelData
                    highlighted: ListView.isCurrentItem
                    contentItem: Text { text: navDelegate.text; color: navDelegate.highlighted ? root.theme.accent : root.theme.text; font.pixelSize: 14; font.weight: navDelegate.highlighted ? Font.DemiBold : Font.Normal; verticalAlignment: Text.AlignVCenter; leftPadding: 18 }
                    background: Rectangle { color: navDelegate.highlighted ? root.theme.accentSoft : "transparent" }
                    onClicked: nav.currentIndex = index
                }
            }

            Rectangle { Layout.preferredWidth: 1; Layout.fillHeight: true; color: theme.border }

            StackLayout {
                id: settingsPages
                objectName: "settingsPages"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumWidth: 0
                Layout.minimumHeight: 0
                clip: true
                currentIndex: nav.currentIndex

                ScrollView {
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: parent.width - 48
                        x: 24
                        y: 22
                        spacing: 16
                        Text { text: "常规设置"; color: theme.text; font.pixelSize: 17; font.weight: Font.DemiBold }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            LabeledField { id: directoryField; objectName: "settingsDownloadDirectoryField"; theme: root.theme; label: "默认下载目录"; Layout.fillWidth: true }
                            PrimaryButton {
                                objectName: "settingsBrowseDownloadDirectoryButton"
                                theme: root.theme
                                text: "浏览"
                                Layout.alignment: Qt.AlignBottom
                                onClicked: {
                                    var chosen = backend.chooseDownloadDirectory(directoryField.text)
                                    if (chosen) directoryField.text = chosen
                                }
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            ColumnLayout { Layout.fillWidth: true; Text { text: "默认画质"; color: theme.muted; font.pixelSize: 12 } ThemedComboBox { id: qualityCombo; objectName: "settingsQualityCombo"; theme: root.theme; Layout.fillWidth: true; model: ["原始最高","最高 4K","最高 2K","最高 1080p","最高 720p","仅音频","自定义格式"] } }
                            ColumnLayout { Layout.fillWidth: true; Text { text: "默认容器"; color: theme.muted; font.pixelSize: 12 } ThemedComboBox { id: containerCombo; objectName: "settingsContainerCombo"; theme: root.theme; Layout.fillWidth: true; model: ["自动","MKV","MP4","WEBM","M4A","MP3"] } }
                        }
                        Text { text: "默认主题"; color: theme.muted; font.pixelSize: 12 }
                        ThemedComboBox { id: themeCombo; objectName: "settingsThemeCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["dark", "light", "system"]; model: ["深色", "浅色", "跟随系统"] }
                        Text { text: "下载完成后"; color: theme.muted; font.pixelSize: 12 }
                        ThemedComboBox { id: completionCombo; objectName: "settingsCompletionCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["none","open_folder","exit"]; model: ["不执行操作","打开文件夹","退出 MediaDock"] }
                        CheckBox { id: notificationCheck; text: "显示系统通知" }
                        CheckBox { id: awakeCheck; text: "下载时保持屏幕唤醒" }
                        CheckBox { id: restoreCheck; text: "启动时恢复未完成任务" }
                        Item { Layout.fillHeight: true }
                    }
                }

                ScrollView {
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: parent.width - 48
                        x: 24
                        y: 22
                        spacing: 15
                        Text { text: "网络设置"; color: theme.text; font.pixelSize: 17; font.weight: Font.DemiBold }
                        LabeledField { id: proxyField; theme: root.theme; label: "代理地址"; Layout.fillWidth: true }
                        Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: "使用代理时，MediaDock 将请求交给此 HTTP 代理；具体直连、代理及节点选择由代理程序自身规则决定。"; color: theme.muted; font.pixelSize: 12 }
                        Text { text: "默认网络策略"; color: theme.muted; font.pixelSize: 12 }
                        ThemedComboBox { id: genericRoute; objectName: "settingsGenericRouteCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["proxy","direct"]; model: ["使用代理规则","直连"] }
                        GridLayout {
                            Layout.fillWidth: true; columns: 2; columnSpacing: 18; rowSpacing: 12
                            Text { text: "连接超时（秒）"; color: theme.muted } SpinBox { id: timeoutField; from: 5; to: 600; value: 60 }
                            Text { text: "重试次数"; color: theme.muted } SpinBox { id: retriesField; from: 0; to: 50; value: 5 }
                            Text { text: "请求间隔最小值"; color: theme.muted } SpinBox { id: sleepMin; from: 0; to: 300; value: 8 }
                            Text { text: "请求间隔最大值"; color: theme.muted } SpinBox { id: sleepMax; from: 0; to: 600; value: 15 }
                            Text { text: "分片重试次数"; color: theme.muted } SpinBox { id: fragmentRetries; from: 0; to: 100; value: 10 }
                        }
                        RowLayout {
                            PrimaryButton { theme: root.theme; text: "测试代理"; onClicked: backend.testProxyConnectivity(proxyField.text) }
                            PrimaryButton { theme: root.theme; text: "测试直连"; onClicked: backend.testDirectConnectivity() }
                        }
                        Item { Layout.fillHeight: true }
                    }
                }

                ScrollView {
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: parent.width - 48
                        x: 24
                        y: 22
                        spacing: 15
                        Text { text: "Cookie 设置"; color: theme.text; font.pixelSize: 17; font.weight: Font.DemiBold }
                        Text { Layout.fillWidth: true; text: "Cookie 只交给本机 yt-dlp 使用。日志不会输出 Cookie 内容或 Authorization 信息。"; wrapMode: Text.Wrap; color: theme.muted; font.pixelSize: 12 }
                        Text { text: "YouTube"; color: theme.muted; font.pixelSize: 12 }
                        ThemedComboBox { id: ytCookie; objectName: "settingsYoutubeCookieCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["none","firefox","chrome","edge","file"]; model: ["不使用 Cookie","Firefox","Chrome","Edge","Cookie 文件"] }
                        Text { text: "Bilibili"; color: theme.muted; font.pixelSize: 12 }
                        ThemedComboBox { id: biliCookie; objectName: "settingsBilibiliCookieCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["none","firefox","chrome","edge","file"]; model: ["不使用 Cookie","Firefox","Chrome","Edge","Cookie 文件"] }
                        Text { text: "通用站点"; color: theme.muted; font.pixelSize: 12 }
                        ThemedComboBox { id: genericCookie; objectName: "settingsGenericCookieCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["none","firefox","chrome","edge","file"]; model: ["不使用 Cookie","Firefox","Chrome","Edge","Cookie 文件"] }
                        LabeledField { id: cookieFile; theme: root.theme; label: "cookies.txt 路径"; Layout.fillWidth: true }
                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: chromeWarning.implicitHeight + 24; radius: theme.radiusSmall
                            color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.10)
                            border.color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.35)
                            Text { id: chromeWarning; anchors.fill: parent; anchors.margins: 12; text: "Windows Chrome 可能受 App-Bound Encryption 限制。若出现 DPAPI 解密失败，请改用 Firefox 或手动导入 cookies.txt。"; color: theme.warning; wrapMode: Text.Wrap; font.pixelSize: 12 }
                        }
                        Item { Layout.fillHeight: true }
                    }
                }

                ScrollView {
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: parent.width - 48
                        x: 24
                        y: 22
                        spacing: 14
                        Text { text: "高级设置"; color: theme.text; font.pixelSize: 17; font.weight: Font.DemiBold }
                        LabeledField { id: ytDlpPath; theme: root.theme; label: "yt-dlp 路径（留空自动搜索 PATH）"; Layout.fillWidth: true }
                        LabeledField { id: ffmpegPath; theme: root.theme; label: "FFmpeg 路径（文件或目录）"; Layout.fillWidth: true }
                        LabeledField { id: denoPath; theme: root.theme; label: "Deno 路径"; Layout.fillWidth: true }
                        LabeledField { id: archivePath; theme: root.theme; label: "Archive 目录"; Layout.fillWidth: true }
                        GridLayout {
                            Layout.fillWidth: true; columns: 2; columnSpacing: 18
                            Text { text: "共享模式任务上限"; color: theme.muted } SpinBox { id: concurrency; from: 1; to: 8; value: 1; enabled: backend.concurrencySettings.mode === "shared" }
                            Text { text: "分片并发数"; color: theme.muted } SpinBox { id: fragmentConcurrency; from: 1; to: 32; value: 1 }
                        }
                        LabeledField { id: customArgs; theme: root.theme; label: "自定义 yt-dlp 参数（与软件生成参数分开保存）"; Layout.fillWidth: true }
                        Text { Layout.fillWidth: true; text: "安全提示：自定义参数将按安全分词解析为参数数组，不通过 shell 执行。请勿粘贴包含 Cookie、令牌或签名 URL 的内容。"; color: theme.warning; wrapMode: Text.Wrap; font.pixelSize: 12 }
                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: toolText.implicitHeight + 24; radius: theme.radiusSmall; color: theme.background; border.color: theme.border
                            Text { id: toolText; anchors.fill: parent; anchors.margins: 12; text: backend.toolStatusText || "工具检测将在启动后显示"; color: theme.muted; wrapMode: Text.Wrap; font.pixelSize: 12 }
                        }
                        Item { Layout.fillHeight: true }
                    }
                }

                ToolUpdatesPage {
                    theme: root.theme
                    service: root.backend.toolUpdateService
                    btComponent: root.backend.btController.componentStatus
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumWidth: 0
                    Layout.minimumHeight: 0
                }
                ColumnLayout {
                    Layout.margins: 24
                    Text { text: "下载 / 队列"; color: root.theme.text; font.pixelSize: 17 }
                    Text { text: root.backend.concurrencyUsage; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    PrimaryButton { theme: root.theme; text: "并发设置"; onClicked: queueDialog.open() }
                    Text { text: "与主工具栏使用同一份设置；任务并发不等于单文件连接数。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    Item { Layout.fillHeight: true }
                }
            }
        }

        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: theme.border }
        RowLayout {
            id: settingsActionBar
            objectName: "settingsActionBar"
            Layout.fillWidth: true
            Layout.minimumHeight: 68
            Layout.preferredHeight: 68
            Layout.maximumHeight: 68
            Layout.leftMargin: 20; Layout.rightMargin: 20
            Text { Layout.fillWidth: true; text: backend.statusMessage || "设置保存到本机 JSON 文件"; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight }
            PrimaryButton { theme: root.theme; text: "取消"; onClicked: root.close() }
            PrimaryButton {
                theme: root.theme; primary: true; text: "保存设置"
                onClicked: {
                    if (backend.saveSettings({
                        downloadDirectory: directoryField.text,
                        defaultQuality: qualityCombo.currentText,
                        defaultContainer: containerCombo.currentText.toLowerCase(),
                        theme: themeCombo.values[themeCombo.currentIndex],
                        completionAction: completionCombo.values[completionCombo.currentIndex],
                        showNotifications: notificationCheck.checked,
                        keepAwake: awakeCheck.checked,
                        restoreTasks: restoreCheck.checked,
                        proxyUrl: proxyField.text,
                        defaultRoute: genericRoute.values[genericRoute.currentIndex],
                        socketTimeout: timeoutField.value,
                        retries: retriesField.value,
                        sleepMin: sleepMin.value,
                        sleepMax: sleepMax.value,
                        fragmentRetries: fragmentRetries.value,
                        youtubeCookie: ytCookie.values[ytCookie.currentIndex],
                        bilibiliCookie: biliCookie.values[biliCookie.currentIndex],
                        genericCookie: genericCookie.values[genericCookie.currentIndex],
                        cookieFile: cookieFile.text,
                        ytDlpPath: ytDlpPath.text,
                        ffmpegPath: ffmpegPath.text,
                        denoPath: denoPath.text,
                        archiveDirectory: archivePath.text,
                        maxConcurrent: concurrency.value,
                        fragmentConcurrent: fragmentConcurrency.value,
                        customArgs: customArgs.text
                    })) {
                        root.close()
                    }
                }
            }
        }
    }
}
