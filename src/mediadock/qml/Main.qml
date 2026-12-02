import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "components"
import "themes"

ApplicationWindow {
    id: window
    required property var backend
    width: Math.min(1360, Screen.desktopAvailableWidth > 0 ? Screen.desktopAvailableWidth : 1360)
    height: Math.min(860, Screen.desktopAvailableHeight > 0 ? Screen.desktopAvailableHeight : 860)
    minimumWidth: 680
    minimumHeight: 420
    visible: true
    title: "MediaDock " + backend.appVersion
    color: theme.background

    Theme { id: theme; dark: window.backend.darkTheme }
    readonly property var appTheme: theme
    readonly property var appBackend: window.backend
    property var youtubeContext: ({})
    property string selectedDownloadScope: ""

    readonly property bool analysisMatchesSelection:
        backend.analysisResult.sourceUrl !== undefined
        && backend.analysisMatches(urlField.text, selectedDownloadScope)
    readonly property var visibleAnalysisResult:
        analysisMatchesSelection ? backend.analysisResult : ({})

    function refreshUrlContext() {
        youtubeContext = window.backend.youtubeUrlInfo(urlField.text)
        selectedDownloadScope = youtubeContext.defaultScope || ""
    }
    onSelectedDownloadScopeChanged:
        backend.scheduleAnalysis(urlField.text, selectedDownloadScope)

    palette.window: theme.background
    palette.windowText: theme.text
    palette.base: theme.surface
    palette.alternateBase: theme.surfaceAlt
    palette.text: theme.text
    palette.button: theme.surfaceAlt
    palette.buttonText: theme.text
    palette.highlight: theme.accent
    palette.highlightedText: theme.comboSelectedText
    palette.mid: theme.border

    property bool logsExpanded: false
    readonly property bool compactMode: width < 1050
    readonly property bool compactBtHeight: height < 600

    Connections {
        target: backend
        function onSettingsRequested(section) { settingsDialog.openSection(section) }
        function onTaskSettingsRequested() { taskSettingsDialog.open() }
        function onToastRequested(message, kind) {
            toast.message = message
            toast.kind = kind || "info"
            toast.open()
        }
        function onPasteReady(text) {
            urlField.text = text
            urlField.forceActiveFocus()
        }
        function onPlaylistInspectorRequested() {
            playlistInspector.open()
        }
    }

    BtDetailsDialog { id: btDetailsDialog; parent: Overlay.overlay; theme: window.appTheme; backend: window.backend }
    TaskSettingsDialog { id: taskSettingsDialog; objectName: "taskSettingsDialog"; parent: Overlay.overlay; theme: window.appTheme; backend: window.backend }
    Connections { target: backend; function onBtDetailsRequested() { btDetailsDialog.open() } }

    SettingsDialog {
        id: settingsDialog
        ownerWindow: window
        objectName: "settingsDialog"
        theme: window.appTheme
        backend: window.appBackend
    }

    Popup {
        id: compactAnalysis
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(parent ? parent.width - 36 : 430, 430)
        height: Math.min(parent ? parent.height - 36 : 620, 620)
        modal: true
        padding: 0
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background: Rectangle { color: theme.surface; radius: theme.radiusLarge; border.width: 1; border.color: theme.border }
        contentItem: AnalysisCard {
            objectName: "videoAnalysisPanel"
            theme: window.appTheme
            result: window.visibleAnalysisResult
            busy: backend.analysisBusy
        }
    }

    PlaylistInspector {
        id: playlistInspector
        parent: Overlay.overlay
        anchors.centerIn: parent
        backend: window.appBackend
        theme: window.appTheme
        qualityLabel: qualityCombo.currentText
        containerLabel: containerCombo.currentText
        directory: pathField.text
        forceDirect: forceDirect.checked
        genericRoute: routeCombo.values[routeCombo.currentIndex]
        customFormat: customFormatField.text
    }

    TaskDetailsDialog {
        parent: Overlay.overlay
        anchors.centerIn: parent
        backend: window.appBackend
        theme: window.appTheme
    }

    Popup {
        id: toast
        objectName: "taskToast"
        property string message: ""
        property string kind: "info"
        x: window.width - width - 28
        y: 76
        width: Math.min(460, toastText.implicitWidth + 40)
        height: toastText.implicitHeight + 26
        modal: false
        closePolicy: Popup.NoAutoClose
        enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 160 } }
        exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 160 } }
        onOpened: closeTimer.restart()
        background: Rectangle {
            radius: theme.radius
            color: theme.surface
            border.width: 1
            border.color: toast.kind === "error" ? theme.danger : toast.kind === "warning" ? theme.warning : theme.accent
        }
        contentItem: Text {
            id: toastText
            objectName: "taskToastText"
            text: toast.message
            color: theme.text
            wrapMode: Text.Wrap
            font.pixelSize: 13
            verticalAlignment: Text.AlignVCenter
        }
        Timer { id: closeTimer; interval: 4200; onTriggered: toast.close() }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 54
            color: theme.surface
            border.width: 0

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 16
                spacing: 8

                Rectangle {
                    Layout.preferredWidth: 28
                    Layout.preferredHeight: 28
                    radius: 11
                    gradient: Gradient {
                        GradientStop { position: 0; color: "#7A85FF" }
                        GradientStop { position: 1; color: "#5264E9" }
                    }
                    Text { anchors.centerIn: parent; text: "M"; color: "white"; font.pixelSize: 19; font.weight: Font.Bold }
                }
                ColumnLayout {
                    spacing: 0
                    Text { text: "MediaDock"; color: theme.text; font.pixelSize: 18; font.weight: Font.Bold }
                    Text { visible: window.width > 1100; text: "多站点媒体下载器"; color: theme.subtle; font.pixelSize: 10 }
                }

                Item { Layout.fillWidth: true }

                StatusPill {
                    objectName: "httpProxyStatus"
                    theme: window.appTheme
                    visible: backend.workspace !== "bt"
                    readonly property bool isBtWs: backend.workspace === "bt"
                    readonly property bool isHttpWs: backend.workspace === "http"
                    readonly property string btMode: backend.btController.network || "loopback"
                    readonly property bool needsProxy: isBtWs ? (btMode === "socks5") : (isHttpWs ? backend.fileDownloadSettings.proxy_mode === "configured" : backend.settings.defaultRoute === "proxy")
                    readonly property string routeLabel: isBtWs ? "BT 模式：" : (isHttpWs ? "普通默认：" : "视频默认：")
                    readonly property string routeState: isBtWs ? (btMode === "direct" ? "Direct" : btMode === "loopback" ? "本机演示" : (backend.proxyAvailable ? "SOCKS5 可用" : "代理不可用")) : (needsProxy ? (backend.proxyAvailable ? "代理可用" : "代理不可用") : "Direct")
                    text: routeLabel + routeState
                    TapHandler { onTapped: backend.openSettings(isBtWs ? "bt" : "network") }
                    statusColor: !needsProxy || backend.proxyAvailable ? theme.success : theme.danger
                }
                StatusPill {
                    theme: window.appTheme
                    visible: backend.toolUpdateService.availableUpdateCount > 0
                    text: "3 个媒体组件中有 " + backend.toolUpdateService.availableUpdateCount + " 个可更新"
                    statusColor: theme.warning
                    TapHandler { onTapped: backend.openSettings("components") }
                }
                PrimaryButton { objectName: "videoWorkspaceEntry"; theme: window.appTheme; compact: true; primary: backend.workspace === "video"; text: (window.width < 1050 ? "视频 " : "视频下载 ") + backend.workspaceStats.video.active + "/" + backend.workspaceStats.video.cap; onClicked: backend.setWorkspace("video") }
                PrimaryButton { objectName: "httpWorkspaceEntry"; theme: window.appTheme; compact: true; primary: backend.workspace === "http"; text: (window.width < 1050 ? "普通 " : "普通下载 ") + backend.workspaceStats.http.active + "/" + backend.workspaceStats.http.cap; onClicked: backend.setWorkspace("http") }
                PrimaryButton { objectName: "btWorkspaceEntry"; theme: window.appTheme; compact: true; primary: backend.workspace === "bt"; text: "BT / 磁力 " + backend.workspaceStats.bt.active + "/" + backend.workspaceStats.bt.cap; onClicked: backend.setWorkspace("bt") }
                PrimaryButton { objectName: "settingsEntry"; theme: window.appTheme; compact: true; text: "设置"; onClicked: backend.openSettings("general") }
            }
        }

        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: theme.border }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: backend.workspaceDiagnosticsOk ? 0 : diagnosticContent.implicitHeight + (backend.workspace === "bt" ? 4 : 22)
            visible: !backend.workspaceDiagnosticsOk
            color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, theme.dark ? 0.08 : 0.12)
            clip: true
            Behavior on Layout.preferredHeight { enabled: backend.workspace !== "bt"; NumberAnimation { duration: 180 } }
            RowLayout {
                id: diagnosticContent
                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: 24; anchors.rightMargin: 24
                Text { text: "环境提示"; color: theme.warning; font.weight: Font.DemiBold; font.pixelSize: 12 }
                Text { objectName: "workspaceDiagnosticsBanner"; Layout.fillWidth: true; text: backend.workspaceDiagnosticsSummary || "正在检查当前工作区环境…"; color: theme.text; font.pixelSize: 12; elide: Text.ElideRight }
                PrimaryButton { theme: window.appTheme; compact: true; implicitHeight: window.compactBtHeight ? 24 : 32; text: "重新检测"; onClicked: backend.runDiagnostics() }
                PrimaryButton { theme: window.appTheme; compact: true; implicitHeight: window.compactBtHeight ? 24 : 32; text: "查看设置"; onClicked: backend.openSettings("components") }
            }
        }

        ColumnLayout {
            id: workspaceContent
            objectName: "workspaceArea"
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.leftMargin: 16; Layout.rightMargin: 16
            Layout.topMargin: 8; Layout.bottomMargin: 8
            spacing: 8

            SectionCard {
                objectName: "videoInputArea"
                visible: backend.workspace === "video"
                Layout.fillWidth: true
                Layout.preferredHeight: 56
                theme: window.appTheme

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 0

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 9
                        TextField {
                            id: urlField
                            objectName: "videoSource"
                            Layout.fillWidth: true
                            implicitHeight: 38
                            placeholderText: "粘贴 YouTube、Bilibili 或其他 yt-dlp 可解析链接"
                            color: theme.text
                            placeholderTextColor: theme.subtle
                            selectByMouse: true
                            inputMethodHints: Qt.ImhUrlCharactersOnly
                            onTextChanged: {
                                window.refreshUrlContext()
                                backend.scheduleAnalysis(text, window.selectedDownloadScope)
                            }
                            onAccepted: backend.analyze(urlField.text, window.selectedDownloadScope)
                            background: Rectangle {
                                radius: theme.radius
                                color: theme.surface
                                border.width: parent.activeFocus ? 2 : 1
                                border.color: parent.activeFocus ? theme.accent : theme.border
                            }
                        }
                        PrimaryButton {
                            theme: window.appTheme; compact: true
                            text: backend.analysisBusy ? "取消分析" : "分析"
                            enabled: !backend.toolUpdateService.updating
                                && (backend.analysisBusy || urlField.text.trim().length > 0)
                            onClicked: backend.analysisBusy ? backend.cancelAnalysis() : backend.analyze(urlField.text, window.selectedDownloadScope)
                        }
                        PrimaryButton {
                            objectName: "videoStart"; theme: window.appTheme; compact: true; primary: true; text: "下载"
                            enabled: !backend.toolUpdateService.updating
                                && urlField.text.trim().length > 0
                                && (window.selectedDownloadScope !== "playlist" || window.analysisMatchesSelection)
                            onClicked: backend.addDownload(urlField.text, true, qualityCombo.currentText, containerCombo.currentText, pathField.text, forceDirect.checked, routeCombo.values[routeCombo.currentIndex], customFormatField.text, window.selectedDownloadScope)
                        }
                        PrimaryButton {
                            objectName: "videoOptions"; theme: window.appTheme; compact: true; text: "选项"
                            onClicked: videoOptions.open()
                        }
                    }
                    Popup {
                        id: videoOptions; objectName: "videoOptionsDialog"; parent: Overlay.overlay; anchors.centerIn: parent
                        width: Math.min(760, parent.width - 32); height: Math.min(460, parent.height - 32); modal: true; padding: 16
                        background: Rectangle { color: theme.surface; radius: 12; border.width: 1; border.color: theme.border }
                        contentItem: ColumnLayout {
                        Text { Layout.fillWidth: true; text: "视频下载 · 本次选项（全局默认值在设置中保存）"; color: theme.text; font.pixelSize: 14; wrapMode: Text.Wrap }
                        ScrollView {
                            id: videoOptionsScroll; objectName: "videoOptionsScroll"
                            Layout.fillWidth: true; Layout.fillHeight: true; contentWidth: availableWidth; clip: true
                            ColumnLayout {
                                width: videoOptionsScroll.availableWidth; spacing: 10
                                GridLayout {
                                    Layout.fillWidth: true; columns: 2; columnSpacing: 12; rowSpacing: 10
                                    Text { text: "画质"; color: theme.muted }
                                    ThemedComboBox { id: qualityCombo; objectName: "mainQualityCombo"; theme: window.appTheme; Layout.fillWidth: true; model: ["原始最高","最高 4K","最高 2K","最高 1080p","最高 720p","仅音频","自定义格式"]; currentIndex: Math.max(0, model.indexOf(backend.defaultQuality)) }
                                    Text { text: "容器"; color: theme.muted }
                                    ThemedComboBox { id: containerCombo; objectName: "mainContainerCombo"; theme: window.appTheme; Layout.fillWidth: true; model: ["自动","MKV","MP4","WebM","M4A","MP3"]; currentIndex: Math.max(0, model.map(function(x){ return x.toLowerCase() }).indexOf((backend.defaultContainer || "mkv").toLowerCase())) }
                                    Text { text: "本次路由"; color: theme.muted }
                                    ThemedComboBox { id: routeCombo; objectName: "mainRouteCombo"; theme: window.appTheme; Layout.fillWidth: true; property var values: ["auto", "direct", "proxy"]; model: ["默认网络策略", "本次直连", "使用代理规则"] }
                                    Text { visible: qualityCombo.currentText === "自定义格式"; text: "格式表达式"; color: theme.muted }
                                    TextField { id: customFormatField; visible: qualityCombo.currentText === "自定义格式"; Layout.fillWidth: true; placeholderText: "yt-dlp 格式表达式"; color: theme.text; selectByMouse: true }
                                }
                                Text { text: "保存目录"; color: theme.muted }
                                RowLayout {
                                    Layout.fillWidth: true
                                    TextField { id: pathField; objectName: "mainDownloadDirectoryField"; Layout.fillWidth: true; implicitHeight: 38; text: backend.currentDownloadDirectory; color: theme.text; selectByMouse: true; onTextChanged: backend.setCurrentDownloadDirectory(text) }
                                    PrimaryButton { theme: window.appTheme; compact: true; text: "浏览"; onClicked: { var chosen = backend.chooseDownloadDirectory(pathField.text); if (chosen) pathField.text = chosen } }
                                    DownloadDirectoryMenu { theme: window.appTheme; backend: window.backend; kind: "video"; defaultDirectory: backend.downloadDirectory; onSelected: path => pathField.text = path }
                                    PrimaryButton { theme: window.appTheme; compact: true; text: "打开"; onClicked: backend.openDirectory(pathField.text) }
                                }
                                CheckBox { id: forceDirect; text: "本次强制直连"; visible: false }
                                RowLayout {
                                    Layout.fillWidth: true; visible: window.youtubeContext.isYouTube === true
                                    Text { text: "下载范围"; color: theme.muted }
                                    ThemedComboBox { id: scopeCombo; objectName: "downloadScopeCombo"; theme: window.appTheme; Layout.fillWidth: true; model: ["仅当前视频", "整个播放列表"]; property var values: ["current_video", "playlist"]; currentIndex: window.selectedDownloadScope === "playlist" ? 1 : 0; enabled: window.youtubeContext.hasVideo && window.youtubeContext.hasPlaylist; onActivated: window.selectedDownloadScope = values[currentIndex] }
                                    PrimaryButton { theme: window.appTheme; compact: true; text: "播放列表分析"; visible: window.youtubeContext.hasPlaylist === true; enabled: !backend.toolUpdateService.updating && !backend.playlistAnalysisBusy; onClicked: backend.openPlaylistInspector(urlField.text) }
                                }
                                Text { Layout.fillWidth: true; visible: window.youtubeContext.isMix === true && window.selectedDownloadScope === "playlist"; text: "这是 YouTube 自动生成的动态合辑，条目数量可能很多并会随时间变化。"; color: theme.warning; wrapMode: Text.Wrap }
                            }
                        }
                    Flow {
                        Layout.fillWidth: true; spacing: 8
                        PrimaryButton { objectName: "videoEnqueue"; theme: window.appTheme; compact: true; text: "仅加入队列"; enabled: !backend.toolUpdateService.updating && urlField.text.trim().length > 0 && (window.selectedDownloadScope !== "playlist" || window.analysisMatchesSelection); onClicked: if (backend.addDownload(urlField.text, false, qualityCombo.currentText, containerCombo.currentText, pathField.text, forceDirect.checked, routeCombo.values[routeCombo.currentIndex], customFormatField.text, window.selectedDownloadScope)) videoOptions.close() }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "粘贴"; onClicked: backend.requestPaste() }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "清空链接"; onClicked: { urlField.clear(); videoOptions.close(); urlField.forceActiveFocus() } }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "全局默认设置"; onClicked: { videoOptions.close(); backend.openSettings("video") } }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "完成"; onClicked: videoOptions.close() }
                    }
                        }
                    }
                }
            }

            SectionCard {
                objectName: "httpInputArea"; visible: backend.workspace === "http"
                Layout.fillWidth: true; Layout.preferredHeight: 56
                theme: window.appTheme
                HttpImportPane { anchors.fill: parent; anchors.margins: 8; theme: window.appTheme; backend: window.backend }
            }
            SectionCard {
                objectName: "btInputArea"; visible: backend.workspace === "bt"
                Layout.fillWidth: true; Layout.preferredHeight: 56
                theme: window.appTheme
                RowLayout {
                    anchors.fill: parent; anchors.margins: 8; spacing: 8
                    TextField { id: btEntrySource; objectName: "btEntrySource"; Layout.fillWidth: true; implicitHeight: 38; selectByMouse: true; placeholderText: "Magnet 或种子 URL"; onAccepted: window.openBtImport(text) }
                    PrimaryButton { objectName: "btOpenTorrent"; theme: window.appTheme; compact: true; text: "打开 torrent"; enabled: backend.btImports.inputEditable; onClicked: { var chosen = backend.btController.chooseTorrent(); if (chosen) window.openBtImport(chosen) } }
                    PrimaryButton { objectName: "btAddTask"; theme: window.appTheme; compact: true; primary: true; text: "新增任务"; onClicked: window.openBtImport(btEntrySource.text) }
                    Text { text: ({loopback: "Loopback", direct: "Direct", socks5: "SOCKS5 TCP"})[backend.btController.networkProfile.mode]; color: theme.muted; font.pixelSize: 11 }
                }
            }

            RowLayout {
                objectName: "workspaceTaskArea"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 120
                spacing: 0

                SectionCard {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.preferredWidth: 900
                    theme: window.appTheme

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 8
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "任务队列"; color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold }
                            Text { text: "· " + backend.workspaceStats[backend.workspace].total + " 个任务"; color: theme.muted; font.pixelSize: 12 }
                            Item { Layout.fillWidth: true }
                            PrimaryButton {
                                objectName: "videoAnalysisButton"
                                theme: window.appTheme
                                compact: true
                                visible: backend.workspace === "video"
                                text: "分析详情"
                                enabled: backend.analysisBusy || !!window.visibleAnalysisResult.title
                                onClicked: compactAnalysis.open()
                            }
                            ThemedComboBox {
                                objectName: "taskViewChoice"; theme: window.appTheme
                                model: ["紧凑卡片", "紧凑列表"]
                                currentIndex: backend.taskViews[backend.workspace] === "list" ? 1 : 0
                                onActivated: {
                                    backend.setTaskView(backend.workspace, currentIndex === 1 ? "list" : "cards")
                                    currentIndex = Qt.binding(function() { return backend.taskViews[backend.workspace] === "list" ? 1 : 0 })
                                }
                            }
                            PrimaryButton { theme: window.appTheme; compact: true; text: "全部开始"; enabled: !backend.toolUpdateService.updating; onClicked: backend.startAll() }
                            PrimaryButton { theme: window.appTheme; compact: true; text: "清理已完成"; onClicked: backend.clearCompleted() }
                            PrimaryButton { theme: window.appTheme; compact: true; text: "日志"; onClicked: btLogDialog.open() }
                        }

                        StackLayout {
                            objectName: "workspaceLists"
                            Layout.fillWidth: true; Layout.fillHeight: true
                            currentIndex: ["video", "http", "bt"].indexOf(backend.workspace)
                            WorkspaceTaskList { workspaceKind: "video"; model: backend.videoTaskModel; backend: window.backend; theme: window.appTheme }
                            WorkspaceTaskList { workspaceKind: "http"; model: backend.httpTaskModel; backend: window.backend; theme: window.appTheme }
                            WorkspaceTaskList { workspaceKind: "bt"; model: backend.btTaskModel; backend: window.backend; theme: window.appTheme }
                        }
                    }
                }

            }

            Rectangle {
                Layout.fillWidth: true
                visible: logsExpanded
                Layout.preferredHeight: 160
                radius: theme.radius
                color: theme.surface
                border.width: 1
                border.color: theme.border
                clip: true
                Behavior on Layout.preferredHeight { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

                ColumnLayout {
                    anchors.fill: parent
                    spacing: 0
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.preferredHeight: backend.workspace === "bt" ? 32 : 43
                        Layout.leftMargin: 14; Layout.rightMargin: 10
                        Text { text: logsExpanded ? "⌄  运行日志" : "›  运行日志"; color: theme.text; font.pixelSize: 13; font.weight: Font.Medium }
                        Text { text: backend.lastLogLine || "日志默认折叠，敏感 URL 会自动脱敏"; color: theme.subtle; font.pixelSize: 11; Layout.fillWidth: true; elide: Text.ElideRight }
                        CheckBox { text: "详细"; checked: backend.verboseLogging; onToggled: backend.setVerboseLogging(checked) }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "复制"; visible: logsExpanded; onClicked: { logText.selectAll(); logText.copy(); logText.deselect() } }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "清空"; visible: logsExpanded; onClicked: backend.clearLogs() }
                        PrimaryButton { theme: window.appTheme; compact: true; text: logsExpanded ? "收起" : "展开"; onClicked: { if (backend.workspace === "bt") btLogDialog.open(); else logsExpanded = !logsExpanded } }
                    }
                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: logsExpanded ? 1 : 0; color: theme.border }
                    ScrollView {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        visible: logsExpanded && backend.workspace !== "bt"
                        TextArea {
                            id: logText
                            text: backend.logsText
                            readOnly: true
                            selectByMouse: true
                            wrapMode: TextEdit.NoWrap
                            color: theme.muted
                            font.family: "Cascadia Mono"
                            font.pixelSize: 11
                            background: Rectangle { color: "transparent" }
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: !window.compactBtHeight
                Layout.preferredHeight: backend.workspace === "bt" ? 18 : 28
                spacing: 16
                Text { text: "等待 " + backend.waitingCount; color: theme.muted; font.pixelSize: 11 }
                Text { text: "下载中 " + backend.downloadingCount; color: theme.info; font.pixelSize: 11 }
                Text { visible: backend.workspace === "bt" || backend.seedingCount > 0; text: "做种中 " + backend.seedingCount; color: theme.success; font.pixelSize: 11 }
                Text { visible: backend.seedingCount > 0; text: "活动 " + backend.activeCount; color: theme.muted; font.pixelSize: 11 }
                Text { text: "已完成 " + backend.completedCount; color: theme.success; font.pixelSize: 11 }
                Text { text: "失败 " + backend.failedCount; color: backend.failedCount > 0 ? theme.danger : theme.muted; font.pixelSize: 11 }
                Text { text: backend.diskFreeText; color: theme.muted; font.pixelSize: 11; elide: Text.ElideRight; Layout.maximumWidth: 170 }
                Item { Layout.fillWidth: true }
                Text { text: backend.statusMessage || "就绪"; color: theme.muted; font.pixelSize: 11; elide: Text.ElideRight; Layout.maximumWidth: 500 }
            }
        }
    }

    function openBtImport(source) {
        btImportWindow.expectedOperation = ""
        btImportWindow.open()
        btImportPane.sourceText = source
        if (source.trim().length > 0) backend.btImports.submitPreviewInput(source, "", false, false)
    }
    BtAuxiliaryWindow {
        id: btImportWindow; objectName: "btImportWindow"; title: "MediaDock · 添加 BT 任务"
        windowKind: "add"; ownerWindow: window; backend: window.appBackend; theme: window.appTheme
        modality: Qt.WindowModal
        property string expectedOperation: ""
        onVisibleChanged: if (!visible) { expectedOperation = ""; backend.btImports.cancelInputPreview() }
        BtImportPane {
            id: btImportPane; anchors.fill: parent; anchors.margins: 12
            theme: window.appTheme; backend: window.backend
            onSubmissionStarted: function(operationId) { btImportWindow.expectedOperation = operationId }
        }
        Connections {
            target: backend.btController
            function onTaskCreated(taskId, operationId) {
                if (btImportWindow.visible && operationId === btImportWindow.expectedOperation) btImportWindow.close()
            }
        }
    }

    Dialog {
        id: btLogDialog; objectName: "runtimeLogDialog"; title: "运行日志"; modal: true; parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(900, window.width - 40); height: Math.min(600, window.height - 40)
        contentItem: ScrollView {
            TextArea { text: backend.logsText; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; color: theme.text }
        }
        standardButtons: Dialog.Close
        onOpened: standardButton(Dialog.Close).text = "关闭"
    }
    BtAuxiliaryWindow {
        id: btFilesWindow; objectName: "btFilesWindow"; title: "MediaDock · BT 文件管理"
        windowKind: "files"; ownerWindow: window; backend: window.appBackend; theme: window.appTheme
        onVisibleChanged: if (!visible) backend.btController.closeFiles()
        BtFileManagerPane { anchors.fill: parent; anchors.margins: 12; theme: window.appTheme; controller: window.backend.btController }
        Connections { target: backend.btController; function onFileManagementRequested() { btFilesWindow.open() } }
    }
    Component.onCompleted: {
        window.refreshUrlContext()
        window.backend.uiReady()
    }
    onClosing: function(close) {
        close.accepted = window.backend.requestExit()
        if (close.accepted) { btImportWindow.close(); btFilesWindow.close(); settingsDialog.close() }
    }
    Connections {
        target: window.backend
        function onExitReady() { btImportWindow.close(); btFilesWindow.close(); settingsDialog.close(); window.close() }
    }
}
