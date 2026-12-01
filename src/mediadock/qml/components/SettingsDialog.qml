import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: root
    required property var theme
    required property var backend
    required property var ownerWindow
    transientParent: ownerWindow
    modality: Qt.ApplicationModal
    flags: Qt.Dialog | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowCloseButtonHint
    visible: false
    title: "MediaDock · 全局设置"
    color: theme.surface
    palette: ownerWindow.palette
    property var screenBounds: ({width: 1000, height: 740})
    minimumWidth: Math.min(900, screenBounds.width)
    minimumHeight: Math.min(600, screenBounds.height)
    maximumWidth: screenBounds.width
    maximumHeight: screenBounds.height
    function open() {
        var geometry = backend.settingsGeometry(ownerWindow.screen.name)
        screenBounds = geometry.bounds
        width = geometry.width; height = geometry.height; x = geometry.x; y = geometry.y
        visible = true; raise(); requestActivate()
    }
    Shortcut { sequence: "Escape"; enabled: root.visible; onActivated: root.close() }
    onActiveFocusItemChanged: Qt.callLater(revealFocus)
    function revealFocus() {
        var focus = activeFocusItem
        if (!visible || !focus) return
        var pages = {general: generalScroll, file: fileScroll, network: networkScroll, bt: btScroll, video: videoScroll}
        var scroll = pages[currentSection]
        if (!scroll || !scroll.contentItem) return
        var flick = scroll.contentItem
        var ancestor = focus.parent
        while (ancestor && ancestor !== flick.contentItem) ancestor = ancestor.parent
        if (!ancestor) return
        var top = focus.mapToItem(flick.contentItem, 0, 0).y
        if (top < flick.contentY) flick.contentY = Math.max(0, top - 8)
        else if (top + focus.height > flick.contentY + flick.height)
            flick.contentY = Math.min(flick.contentHeight - flick.height, top + focus.height - flick.height + 8)
    }
    readonly property var sections: ["general", "network", "video", "file", "bt", "components"]
    readonly property string currentSection: sections[nav.currentIndex]
    function openSection(section) {
        var position = sections.indexOf(section === "downloads" ? "general" : section)
        nav.currentIndex = position < 0 ? 0 : position
        if (!visible) open()
    }
    onVisibleChanged: if (visible) {
        var s = backend.settings || {}
        videoDefaults.load(s.videoDirectory || "", s.videoDownloadLimit || 0, 0)
        fileDefaults.load(s.fileDirectory || "", s.fileDownloadLimit || 0, 0)
        btDefaults.load(s.btDirectory || "", s.btDownloadLimit || 0, s.btUploadLimit || 0)
        fileConnections.currentIndex = Math.max(0, fileConnections.model.indexOf(String(s.fileDefaultConnections || 4)))
        qualityCombo.currentIndex = Math.max(0, qualityCombo.model.indexOf(s.defaultQuality || "原始最高"))
        containerCombo.currentIndex = Math.max(0, containerCombo.model.indexOf((s.defaultContainer || "mkv").toUpperCase()))
        themeCombo.currentIndex = Math.max(0, themeCombo.values.indexOf(s.theme || "dark"))
        completionCombo.currentIndex = Math.max(0, completionCombo.values.indexOf(s.completionAction || "none"))
        notificationCheck.checked = s.showNotifications !== false; awakeCheck.checked = s.keepAwake === true; restoreCheck.checked = s.restoreTasks !== false
        proxyField.text = s.proxyUrl || ""; genericRoute.currentIndex = Math.max(0, genericRoute.values.indexOf(s.defaultRoute || "direct"))
        timeoutField.value = s.socketTimeout || 60; retriesField.value = s.retries === undefined ? 5 : s.retries
        sleepMin.value = s.sleepMin === undefined ? 8 : s.sleepMin; sleepMax.value = s.sleepMax === undefined ? 15 : s.sleepMax
        fragmentRetries.value = s.fragmentRetries === undefined ? 10 : s.fragmentRetries
        ytCookie.currentIndex = Math.max(0, ytCookie.values.indexOf(s.youtubeCookie || "firefox"))
        biliCookie.currentIndex = Math.max(0, biliCookie.values.indexOf(s.bilibiliCookie || "none"))
        genericCookie.currentIndex = Math.max(0, genericCookie.values.indexOf(s.genericCookie || "none"))
        cookieFile.text = s.cookieFile || ""; toolsPage.load()
        archivePath.text = s.archiveDirectory || ""; fragmentConcurrency.value = s.fragmentConcurrent || 1; customArgs.text = s.customArgs || ""
        var seedMode = s.btSeedingMode || "timed"
        var seedMinutes = s.btSeedingMinutes === undefined ? 60 : Number(s.btSeedingMinutes)
        if (seedMode === "off") btSeedingPreset.currentIndex = 0
        else if (seedMode === "continuous") btSeedingPreset.currentIndex = 4
        else if (seedMinutes === 30) btSeedingPreset.currentIndex = 1
        else if (seedMinutes === 60) btSeedingPreset.currentIndex = 2
        else if (seedMinutes === 120) btSeedingPreset.currentIndex = 3
        else { btSeedingPreset.currentIndex = 5; btSeedingMinutesSpin.value = Math.max(1, seedMinutes || 60) }
        queuePane.load(); btPolicy.load(); btPane.load(); globalTrackers.load()
        backend.refreshCacheStats()
    }
    function btSeedingModeValue() {
        var idx = btSeedingPreset.currentIndex
        if (idx === 0) return "off"
        if (idx === 4) return "continuous"
        return "timed"
    }
    function btSeedingMinutesValue() {
        var idx = btSeedingPreset.currentIndex
        if (idx === 0 || idx === 4) return 0
        if (idx === 1) return 30
        if (idx === 2) return 60
        if (idx === 3) return 120
        return btSeedingMinutesSpin.value
    }
    onClosing: { backend.saveSettingsGeometry(x, y, width, height); backend.btImports.cancelSources() }
    background: Rectangle { color: root.theme.surface; radius: root.theme.radiusLarge; border.width: 1; border.color: root.theme.border }
    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        RowLayout {
            Layout.fillWidth: true; Layout.preferredHeight: 56; Layout.leftMargin: 20; Layout.rightMargin: 16
            Text { text: "全局设置"; color: root.theme.text; font.pixelSize: 20; font.weight: Font.DemiBold }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; compact: true; text: "关闭"; onClicked: root.close() }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: root.theme.border }
        RowLayout {
            id: settingsBody; objectName: "settingsBody"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0; spacing: 0; clip: true
            ListView {
                id: nav; objectName: "settingsNavigation"
                Layout.preferredWidth: root.width < 800 ? 132 : 172; Layout.minimumWidth: Layout.preferredWidth; Layout.maximumWidth: Layout.preferredWidth
                Layout.fillHeight: true; clip: true; currentIndex: 0
                model: ["常规", "网络", "视频下载", "普通下载", "BT / Magnet", "组件与诊断"]
                Rectangle { anchors.fill: parent; z: -1; color: root.theme.background }
                delegate: ItemDelegate {
                    id: navDelegate
                    required property string modelData
                    required property int index
                    width: ListView.view.width; height: 48; text: modelData; highlighted: ListView.isCurrentItem
                    contentItem: Text { text: navDelegate.text; color: navDelegate.highlighted ? root.theme.accent : root.theme.text; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter; leftPadding: 14 }
                    background: Rectangle { color: navDelegate.highlighted ? root.theme.accentSoft : "transparent" }
                    onClicked: nav.currentIndex = index
                }
            }
            Rectangle { Layout.preferredWidth: 1; Layout.fillHeight: true; color: root.theme.border }
            StackLayout {
                id: settingsPages; objectName: "settingsPages"
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumWidth: 0; Layout.minimumHeight: 0; clip: true; currentIndex: ({general: 0, file: 1, network: 2, bt: 3, video: 4, components: 5})[root.currentSection]
                SettingsScrollView {
                    id: generalScroll; objectName: "generalSettingsScroll"; clip: true; contentWidth: availableWidth; contentHeight: generalContent.implicitHeight + 36
                    ColumnLayout {
                        id: generalContent; height: implicitHeight
                        width: generalScroll.availableWidth - 40; x: 20; y: 18; spacing: 14
                        Text { text: "常规"; color: root.theme.text; font.pixelSize: 17 }
                        Text { text: "默认主题"; color: root.theme.muted }
                        ThemedComboBox { id: themeCombo; objectName: "settingsThemeCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["dark", "light", "system"]; model: ["深色", "浅色", "跟随系统"] }
                        Text { text: "下载完成后"; color: root.theme.muted }
                        ThemedComboBox { id: completionCombo; objectName: "settingsCompletionCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["none", "open_folder", "exit"]; model: ["不执行操作", "打开文件夹", "退出 MediaDock"] }
                        Text { Layout.columnSpan: 2; Layout.fillWidth: true; text: "BT 开启定时做种时，“退出 MediaDock”会待计划做种结束且队列空闲后执行；持续做种不会自动退出。"; color: root.theme.muted; font.pixelSize: 11; wrapMode: Text.Wrap }
                        CheckBox { id: notificationCheck; text: "显示系统通知" }
                        CheckBox { id: awakeCheck; text: "下载时保持屏幕唤醒" }
                        CheckBox { id: restoreCheck; objectName: "settingsRestoreTasks"; text: "启动时恢复正常退出中断的任务" }
                        Rectangle { Layout.fillWidth: true; height: 1; color: root.theme.border }
                        ColumnLayout {
                            objectName: "cacheManagementPane"
                            Layout.fillWidth: true; spacing: 8
                            Text { text: "缓存管理"; color: root.theme.text; font.pixelSize: 15 }
                            Text {
                                objectName: "cacheSizeSummary"
                                text: "可清理图片缓存：" + (root.backend.cacheStats.formatted_total || "0 B")
                                    + "（缩略图 " + (root.backend.cacheStats.file_count || 0) + " 项 · Qt 网络缓存 "
                                    + (root.backend.cacheStats.network_count || 0) + " 项）"
                                color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true
                            }
                            Text {
                                text: "仅清理 ThumbnailCache 缩略图与 Qt 网络图片缓存；绝不删除数据库、设置、元数据、断点或下载文件。"
                                color: root.theme.muted; font.pixelSize: 11; wrapMode: Text.Wrap; Layout.fillWidth: true
                            }
                            RowLayout {
                                spacing: 10
                                PrimaryButton { objectName: "cacheRefreshButton"; theme: root.theme; compact: true; text: "刷新"; enabled: !(root.backend.cacheStats.busy); onClicked: root.backend.refreshCacheStats() }
                                PrimaryButton { objectName: "cacheClearButton"; theme: root.theme; compact: true; text: "清理缓存"; enabled: !(root.backend.cacheStats.busy); onClicked: cacheClearConfirm.open() }
                            }
                            Text {
                                objectName: "cacheClearResult"
                                visible: (root.backend.cacheLastResult.summary || "").length > 0
                                text: root.backend.cacheLastResult.summary || ""
                                color: root.theme.text; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true
                            }
                        }
                        ConcurrencySettingsPane { id: queuePane; theme: root.theme; backend: root.backend; Layout.fillWidth: true }
                    }
                }
                SettingsScrollView {
                    id: fileScroll; objectName: "fileSettingsScroll"; clip: true; contentWidth: availableWidth; contentHeight: fileContent.implicitHeight + 36
                    ColumnLayout {
                        id: fileContent; height: implicitHeight
                        width: fileScroll.availableWidth - 40; x: 20; y: 18; spacing: 16
                        Text { text: "普通下载 · HTTP / HTTPS"; color: root.theme.text; font.pixelSize: 17 }
                        TransferDefaultsPane { id: fileDefaults; kind: "file"; theme: root.theme; backend: root.backend; Layout.fillWidth: true }
                        Text { text: "普通文件默认连接数"; color: root.theme.muted }
                        ThemedComboBox { id: fileConnections; objectName: "settingsFileDefaultConnections"; theme: root.theme; model: ["1", "4", "8"] }
                    }
                }
                SettingsScrollView {
                    id: networkScroll; objectName: "networkSettingsScroll"; clip: true; contentWidth: availableWidth; contentHeight: networkContent.implicitHeight + 36
                    ColumnLayout {
                        id: networkContent; height: implicitHeight
                        width: networkScroll.availableWidth - 40; x: 20; y: 18; spacing: 14
                        Text { text: "网络"; color: root.theme.text; font.pixelSize: 17 }
                        LabeledField { id: proxyField; objectName: "settingsProxyUrl"; theme: root.theme; label: "HTTP 代理 URL"; Layout.fillWidth: true }
                        Text { text: "默认网络策略"; color: root.theme.muted }
                        ThemedComboBox { id: genericRoute; objectName: "settingsGenericRouteCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["proxy", "direct"]; model: ["使用代理规则", "Direct 直连"] }
                        Text { text: "Proxy 将请求交给 HTTP 代理，出口由代理规则决定；BT 使用独立的 BT profile。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        GridLayout {
                            columns: 2; columnSpacing: 18; rowSpacing: 12
                            Text { text: "连接超时（秒）"; color: root.theme.muted } SpinBox { id: timeoutField; from: 5; to: 600 }
                            Text { text: "重试次数"; color: root.theme.muted } SpinBox { id: retriesField; from: 0; to: 50 }
                        }
                        Flow {
                            Layout.fillWidth: true; spacing: 8
                            PrimaryButton { theme: root.theme; text: "测试代理"; onClicked: backend.testProxyConnectivity(proxyField.text) }
                            PrimaryButton { objectName: "networkLastSetting"; theme: root.theme; text: "测试直连"; onClicked: backend.testDirectConnectivity() }
                        }
                    }
                }
                SettingsScrollView {
                    id: btScroll; objectName: "btSettingsScroll"; clip: true; contentWidth: availableWidth; contentHeight: btContent.implicitHeight + 36
                    ColumnLayout {
                        id: btContent; height: implicitHeight
                        width: btScroll.availableWidth - 40; x: 20; y: 18; spacing: 22
                        TransferDefaultsPane { id: btDefaults; kind: "bt"; theme: root.theme; backend: root.backend; Layout.fillWidth: true }
                        BtSettingsPane { id: btPane; theme: root.theme; controller: root.backend.btController; Layout.fillWidth: true }
                        Rectangle { Layout.fillWidth: true; height: 1; color: root.theme.border }
                        TrackerSourcesPane { id: globalTrackers; theme: root.theme; backend: root.backend; Layout.fillWidth: true }
                        Rectangle { Layout.fillWidth: true; height: 1; color: root.theme.border }
                        ColumnLayout {
                            objectName: "btSeedingPane"
                            Layout.fillWidth: true; spacing: 8
                            Text { text: "下载完成后做种（仅作用于新 BT 任务）"; color: root.theme.text; font.pixelSize: 15 }
                            Text {
                                text: "默认推荐下载完成后定时做种 1 小时；已有旧任务与旧设置不追溯自动开启上传，仍可手动开始/停止做种。"
                                color: root.theme.muted; font.pixelSize: 11; wrapMode: Text.Wrap; Layout.fillWidth: true
                            }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 10
                                ThemedComboBox {
                                    id: btSeedingPreset; objectName: "settingsBtSeedingPreset"; theme: root.theme
                                    Layout.fillWidth: true
                                    model: ["关闭（完成后停止）", "30 分钟", "1 小时（默认）", "2 小时", "持续做种", "自定义时长（分钟）"]
                                }
                                SpinBox {
                                    id: btSeedingMinutesSpin; objectName: "settingsBtSeedingMinutes"
                                    visible: btSeedingPreset.currentIndex === 5
                                    from: 1; to: 10080; value: 60; editable: true
                                }
                            }
                        }
                        BtQueuePolicyPane { id: btPolicy; theme: root.theme; backend: root.backend; Layout.fillWidth: true }
                    }
                }
                SettingsScrollView {
                    id: videoScroll; objectName: "videoSettingsScroll"; clip: true; contentWidth: availableWidth; contentHeight: videoContent.implicitHeight + 36
                    ColumnLayout {
                        id: videoContent; height: implicitHeight
                        width: videoScroll.availableWidth - 40; x: 20; y: 18; spacing: 14
                        Text { text: "视频 · yt-dlp 默认设置"; color: root.theme.text; font.pixelSize: 17 }
                        TransferDefaultsPane { id: videoDefaults; kind: "video"; theme: root.theme; backend: root.backend; Layout.fillWidth: true }
                        Text { text: "默认画质"; color: root.theme.muted }
                        ThemedComboBox { id: qualityCombo; objectName: "settingsQualityCombo"; theme: root.theme; Layout.fillWidth: true; model: ["原始最高", "最高 4K", "最高 2K", "最高 1080p", "最高 720p", "仅音频", "自定义格式"] }
                        Text { text: "默认容器"; color: root.theme.muted }
                        ThemedComboBox { id: containerCombo; objectName: "settingsContainerCombo"; theme: root.theme; Layout.fillWidth: true; model: ["自动", "MKV", "MP4", "WEBM", "M4A", "MP3"] }
                        GridLayout {
                            columns: 2; columnSpacing: 18; rowSpacing: 12
                            Text { text: "请求间隔最小值"; color: root.theme.muted } SpinBox { id: sleepMin; from: 0; to: 300 }
                            Text { text: "请求间隔最大值"; color: root.theme.muted } SpinBox { id: sleepMax; from: 0; to: 600 }
                            Text { text: "分片重试次数"; color: root.theme.muted } SpinBox { id: fragmentRetries; from: 0; to: 100 }
                            Text { text: "分片并发数"; color: root.theme.muted } SpinBox { id: fragmentConcurrency; from: 1; to: 32 }
                        }
                        Text { text: "Cookie 仅交给本机 yt-dlp；Chrome 加密受限时请使用 Firefox 或 cookies.txt。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        Text { text: "YouTube Cookie"; color: root.theme.muted }
                        ThemedComboBox { id: ytCookie; objectName: "settingsYoutubeCookieCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["none", "firefox", "chrome", "edge", "file"]; model: ["无", "Firefox", "Chrome", "Edge", "Cookie 文件"] }
                        Text { text: "Bilibili Cookie"; color: root.theme.muted }
                        ThemedComboBox { id: biliCookie; objectName: "settingsBilibiliCookieCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["none", "firefox", "chrome", "edge", "file"]; model: ["无", "Firefox", "Chrome", "Edge", "Cookie 文件"] }
                        Text { text: "通用站点 Cookie"; color: root.theme.muted }
                        ThemedComboBox { id: genericCookie; objectName: "settingsGenericCookieCombo"; theme: root.theme; Layout.fillWidth: true; property var values: ["none", "firefox", "chrome", "edge", "file"]; model: ["无", "Firefox", "Chrome", "Edge", "Cookie 文件"] }
                        LabeledField { id: cookieFile; theme: root.theme; label: "cookies.txt 路径"; Layout.fillWidth: true }
                        LabeledField { id: archivePath; theme: root.theme; label: "Archive 目录"; Layout.fillWidth: true }
                        LabeledField { id: customArgs; theme: root.theme; label: "自定义 yt-dlp 参数"; Layout.fillWidth: true }
                        Text { objectName: "videoLastSetting"; text: "参数会安全分词，不通过 shell。请勿粘贴 Cookie、令牌或签名 URL。"; color: root.theme.warning; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    }
                }
                ToolUpdatesPage { id: toolsPage; theme: root.theme; backend: root.backend; service: root.backend.toolUpdateService; btComponent: root.backend.btController.componentStatus; Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0; Layout.minimumWidth: 0 }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: root.theme.border }
        RowLayout {
            id: settingsActionBar; objectName: "settingsActionBar"
            Layout.fillWidth: true; Layout.minimumHeight: 60; Layout.preferredHeight: 60; Layout.maximumHeight: 60; Layout.leftMargin: 20; Layout.rightMargin: 20
            Text { Layout.fillWidth: true; text: root.currentSection === "bt" ? "Tracker 开关在保存设置后生效；BT profile 使用页面内应用" : backend.statusMessage || "全局默认值保存到本机"; color: root.theme.muted; font.pixelSize: 12; elide: Text.ElideRight }
            PrimaryButton { theme: root.theme; text: "取消"; onClicked: root.close() }
            PrimaryButton {
                objectName: "settingsSave"; theme: root.theme; primary: true; text: "保存设置"; enabled: queuePane.valid
                onClicked: if (backend.saveSettings({videoDirectory: videoDefaults.directory, fileDirectory: fileDefaults.directory, btDirectory: btDefaults.directory,
                    videoDownloadLimit: videoDefaults.downloadLimit, fileDownloadLimit: fileDefaults.downloadLimit, btDownloadLimit: btDefaults.downloadLimit, btUploadLimit: btDefaults.uploadLimit, defaultQuality: qualityCombo.currentText,
                    defaultContainer: containerCombo.currentText.toLowerCase(), theme: themeCombo.values[themeCombo.currentIndex], completionAction: completionCombo.values[completionCombo.currentIndex],
                    showNotifications: notificationCheck.checked, keepAwake: awakeCheck.checked, restoreTasks: restoreCheck.checked,
                    proxyUrl: proxyField.text, defaultRoute: genericRoute.values[genericRoute.currentIndex], socketTimeout: timeoutField.value, retries: retriesField.value,
                    sleepMin: sleepMin.value, sleepMax: sleepMax.value, fragmentRetries: fragmentRetries.value,
                    youtubeCookie: ytCookie.values[ytCookie.currentIndex], bilibiliCookie: biliCookie.values[biliCookie.currentIndex], genericCookie: genericCookie.values[genericCookie.currentIndex],
                    cookieFile: cookieFile.text, ytDlpPath: toolsPage.pathDraft.ytDlpPath, ffmpegPath: toolsPage.pathDraft.ffmpegPath, denoPath: toolsPage.pathDraft.denoPath,
                    archiveDirectory: archivePath.text, fileDefaultConnections: Number(fileConnections.currentText), queuePolicy: queuePane.policy(btPolicy.policy()),
                    btSeedingMode: root.btSeedingModeValue(), btSeedingMinutes: root.btSeedingMinutesValue(),
                    fragmentConcurrent: fragmentConcurrency.value, customArgs: customArgs.text, globalTrackers: globalTrackers.draft()})) root.close()
            }
        }
    }
    Dialog {
        id: cacheClearConfirm; objectName: "cacheClearConfirmDialog"
        parent: Overlay.overlay; anchors.centerIn: parent; modal: true
        title: "清理缩略图与网络图片缓存"
        width: Math.min(460, parent ? parent.width - 32 : 460); implicitHeight: 220
        standardButtons: Dialog.Yes | Dialog.No
        onOpened: {
            standardButton(Dialog.Yes).text = "确认清理"
            standardButton(Dialog.No).text = "取消"
            standardButton(Dialog.No).forceActiveFocus()
        }
        contentItem: Text {
            text: "仅清理可再生成的 ThumbnailCache 缩略图图片与 Qt 网络图片缓存，不会删除 mediadock.db、设置、种子元数据、断点或已下载文件。确认继续？"
            color: root.theme.text; wrapMode: Text.Wrap; textFormat: Text.PlainText; font.pixelSize: 13
            verticalAlignment: Text.AlignVCenter
        }
        onAccepted: root.backend.clearThumbnailCache()
    }
}
