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

    BtDownloadDialog { id: btDownloadDialog; parent: Overlay.overlay; theme: window.appTheme; backend: window.backend }
    BtDetailsDialog { id: btDetailsDialog; parent: Overlay.overlay; theme: window.appTheme; backend: window.backend }
    TaskSettingsDialog { id: taskSettingsDialog; objectName: "taskSettingsDialog"; parent: Overlay.overlay; theme: window.appTheme; backend: window.backend }
    Connections { target: backend; function onBtDetailsRequested() { btDetailsDialog.open() } }
    FileDownloadDialog {
        id: fileDownloadDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        backend: window.appBackend
        theme: window.appTheme
    }

    SettingsDialog {
        id: settingsDialog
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
            Layout.preferredHeight: 68
            color: theme.surface
            border.width: 0

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 24
                anchors.rightMargin: 20
                spacing: 12

                Rectangle {
                    Layout.preferredWidth: 36
                    Layout.preferredHeight: 36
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
                    Text { text: "多站点媒体下载器"; color: theme.subtle; font.pixelSize: 10 }
                }

                Item { Layout.fillWidth: true }

                StatusPill {
                    theme: window.appTheme
                    text: backend.networkStatus || "网络检测中"
                    statusColor: backend.proxyAvailable ? theme.success : theme.warning
                }
                StatusPill {
                    theme: window.appTheme
                    text: backend.proxyAvailable ? "代理可用" : "代理不可用"
                    statusColor: backend.proxyAvailable ? theme.success : theme.danger
                }
                StatusPill {
                    theme: window.appTheme
                    visible: backend.toolUpdateService.availableUpdateCount > 0
                    text: "3 个媒体组件中有 " + backend.toolUpdateService.availableUpdateCount + " 个可更新"
                    statusColor: theme.warning
                }
                PrimaryButton {
                    objectName: "addDownloadEntry"; theme: window.appTheme; compact: true; text: "添加下载"
                    onClicked: addDownloadMenu.open()
                    Menu {
                        id: addDownloadMenu
                        MenuItem { text: "视频"; onTriggered: urlField.forceActiveFocus() }
                        MenuItem { objectName: "fileDownloadEntry"; text: "普通文件"; onTriggered: fileDownloadDialog.open() }
                        MenuItem { objectName: "btDownloadEntry"; text: "BT / 磁力"; onTriggered: btDownloadDialog.open() }
                    }
                }
                PrimaryButton { objectName: "settingsEntry"; theme: window.appTheme; compact: true; text: "设置"; onClicked: backend.openSettings("general") }
            }
        }

        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: theme.border }
        ToolButton { objectName: "concurrencySummary"; text: backend.concurrencyUsage; Layout.leftMargin: 20; font.pixelSize: 12; onClicked: backend.openSettings("downloads") }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: backend.diagnosticsOk ? 0 : diagnosticContent.implicitHeight + 22
            visible: !backend.diagnosticsOk
            color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, theme.dark ? 0.08 : 0.12)
            clip: true
            Behavior on Layout.preferredHeight { NumberAnimation { duration: 180 } }
            RowLayout {
                id: diagnosticContent
                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: 24; anchors.rightMargin: 24
                Text { text: "环境提示"; color: theme.warning; font.weight: Font.DemiBold; font.pixelSize: 12 }
                Text { Layout.fillWidth: true; text: backend.diagnosticsSummary || "正在检查 yt-dlp、FFmpeg、ffprobe、Deno、代理和下载目录…"; color: theme.text; font.pixelSize: 12; elide: Text.ElideRight }
                PrimaryButton { theme: window.appTheme; compact: true; text: "重新检测"; onClicked: backend.runDiagnostics() }
                PrimaryButton { theme: window.appTheme; compact: true; text: "查看设置"; onClicked: backend.openSettings("components") }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.leftMargin: 22
            Layout.rightMargin: 22
            Layout.topMargin: 18
            Layout.bottomMargin: 10
            spacing: 14

            SectionCard {
                Layout.fillWidth: true
                Layout.preferredHeight: mixWarning.visible ? 218 : 190
                theme: window.appTheme

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 12

                    Text { text: "添加下载"; color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 9
                        TextField {
                            id: urlField
                            Layout.fillWidth: true
                            implicitHeight: 44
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
                        PrimaryButton { theme: window.appTheme; text: "粘贴"; onClicked: backend.requestPaste() }
                        PrimaryButton { theme: window.appTheme; text: "清空"; onClicked: { urlField.clear(); urlField.forceActiveFocus() } }
                        PrimaryButton {
                            theme: window.appTheme
                            text: backend.analysisBusy ? "取消分析" : "分析"
                            enabled: !backend.toolUpdateService.updating
                                && (backend.analysisBusy || urlField.text.trim().length > 0)
                            onClicked: backend.analysisBusy ? backend.cancelAnalysis() : backend.analyze(urlField.text, window.selectedDownloadScope)
                        }
                        PrimaryButton {
                            theme: window.appTheme; primary: true; text: "立即下载"
                            enabled: !backend.toolUpdateService.updating
                                && urlField.text.trim().length > 0
                                && (window.selectedDownloadScope !== "playlist" || window.analysisMatchesSelection)
                            onClicked: backend.addDownload(urlField.text, true, qualityCombo.currentText, containerCombo.currentText, pathField.text, forceDirect.checked, routeCombo.values[routeCombo.currentIndex], customFormatField.text, window.selectedDownloadScope)
                        }
                        PrimaryButton {
                            theme: window.appTheme; text: "加入队列"
                            enabled: !backend.toolUpdateService.updating
                                && urlField.text.trim().length > 0
                                && (window.selectedDownloadScope !== "playlist" || window.analysisMatchesSelection)
                            onClicked: backend.addDownload(urlField.text, false, qualityCombo.currentText, containerCombo.currentText, pathField.text, forceDirect.checked, routeCombo.values[routeCombo.currentIndex], customFormatField.text, window.selectedDownloadScope)
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        ThemedComboBox { id: qualityCombo; objectName: "mainQualityCombo"; theme: window.appTheme; Layout.preferredWidth: 150; model: ["原始最高","最高 4K","最高 2K","最高 1080p","最高 720p","仅音频","自定义格式"]; currentIndex: Math.max(0, model.indexOf(backend.defaultQuality)) }
                        ThemedComboBox { id: containerCombo; objectName: "mainContainerCombo"; theme: window.appTheme; Layout.preferredWidth: 108; model: ["自动","MKV","MP4","WebM","M4A","MP3"]; currentIndex: Math.max(0, model.map(function(x){ return x.toLowerCase() }).indexOf((backend.defaultContainer || "mkv").toLowerCase())) }
                        TextField {
                            id: pathField
                            objectName: "mainDownloadDirectoryField"
                            Layout.fillWidth: true
                            implicitHeight: 38
                            text: backend.currentDownloadDirectory
                            color: theme.text
                            selectByMouse: true
                            onTextChanged: backend.setCurrentDownloadDirectory(text)
                            background: Rectangle { radius: theme.radiusSmall; color: theme.surface; border.width: 1; border.color: parent.activeFocus ? theme.accent : theme.border }
                        }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "浏览"; onClicked: { var chosen = backend.chooseDownloadDirectory(pathField.text); if (chosen) pathField.text = chosen } }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "打开"; onClicked: backend.openDirectory(pathField.text) }
                        CheckBox { id: forceDirect; text: "本次强制直连"; visible: false }
                        ThemedComboBox {
                            id: routeCombo
                            objectName: "mainRouteCombo"
                            theme: window.appTheme
                            visible: true
                            Layout.preferredWidth: visible ? 112 : 0
                            property var values: ["auto", "direct", "proxy"]
                            model: ["默认网络策略", "本次直连", "使用代理规则"]
                        }
                        TextField {
                            id: customFormatField
                            visible: qualityCombo.currentText === "自定义格式"
                            Layout.preferredWidth: visible ? 170 : 0
                            placeholderText: "yt-dlp 格式表达式"
                            color: theme.text
                            selectByMouse: true
                            background: Rectangle { radius: theme.radiusSmall; color: theme.surface; border.width: 1; border.color: parent.activeFocus ? theme.accent : theme.border }
                        }
                        Text { text: backend.diskFreeText || "磁盘容量待检测"; color: theme.muted; font.pixelSize: 11 }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        visible: window.youtubeContext.isYouTube === true
                        Text { text: "下载范围"; color: theme.muted; font.pixelSize: 12 }
                        ThemedComboBox {
                            id: scopeCombo
                            theme: window.appTheme
                            objectName: "downloadScopeCombo"
                            Layout.preferredWidth: 150
                            model: ["仅当前视频", "整个播放列表"]
                            property var values: ["current_video", "playlist"]
                            currentIndex: window.selectedDownloadScope === "playlist" ? 1 : 0
                            enabled: window.youtubeContext.hasVideo && window.youtubeContext.hasPlaylist
                            onActivated: window.selectedDownloadScope = values[currentIndex]
                        }
                        PrimaryButton {
                            theme: window.appTheme
                            compact: true
                            text: "播放列表分析"
                            visible: window.youtubeContext.hasPlaylist === true
                            enabled: !backend.toolUpdateService.updating && !backend.playlistAnalysisBusy
                            onClicked: backend.openPlaylistInspector(urlField.text)
                        }
                        Text {
                            id: mixWarning
                            Layout.fillWidth: true
                            visible: window.youtubeContext.isMix === true && window.selectedDownloadScope === "playlist"
                            text: "这是 YouTube 自动生成的动态合辑，条目数量可能很多并会随时间变化。"
                            color: theme.warning
                            font.pixelSize: 11
                            wrapMode: Text.Wrap
                        }
                        Item { Layout.fillWidth: !mixWarning.visible }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 14

                SectionCard {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.preferredWidth: 900
                    theme: window.appTheme

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 14
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "任务队列"; color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold }
                            Text { text: backend.totalTaskCount ? "· " + backend.totalTaskCount + " 个任务" : ""; color: theme.muted; font.pixelSize: 12 }
                            Item { Layout.fillWidth: true }
                            PrimaryButton {
                                theme: window.appTheme
                                compact: true
                                visible: window.compactMode
                                text: "分析详情"
                                enabled: backend.analysisBusy || !!window.visibleAnalysisResult.title
                                onClicked: compactAnalysis.open()
                            }
                            PrimaryButton { theme: window.appTheme; compact: true; text: "全部开始"; enabled: !backend.toolUpdateService.updating; onClicked: backend.startAll() }
                            PrimaryButton { theme: window.appTheme; compact: true; text: "清理已完成"; onClicked: backend.clearCompleted() }
                        }

                        ListView {
                            id: taskList
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            spacing: 9
                            model: backend.taskModel
                            boundsBehavior: Flickable.StopAtBounds
                            ScrollBar.vertical: ScrollBar { }

                            delegate: TaskDelegate {
                                required property var model
                                width: taskList.width - (taskList.ScrollBar.vertical.visible ? 12 : 0)
                                theme: window.appTheme
                                taskId: model.taskId
                                title: model.title
                                mediaTitle: model.mediaTitle
                                author: model.author
                                site: model.site
                                status: model.status
                                statusText: model.statusText
                                progress: model.progress
                                speed: model.speed
                                sizeText: model.sizeText
                                eta: model.eta
                                resolution: model.resolution
                                thumbnail: model.thumbnail
                                thumbnailUrl: model.thumbnailUrl
                                expectedFilename: model.expectedFilename
                                finalFilepath: model.finalFilepath
                                fileExists: model.fileExists
                                currentItem: model.currentItem
                                totalItems: model.totalItems
                                errorMessage: model.errorMessage
                                recoveryText: model.recoveryText
                                onPauseRequested: function(id) { backend.pauseTask(id) }
                                onResumeRequested: function(id) { backend.resumeTask(id) }
                                onStartRequested: function(id) { backend.startTask(id) }
                                onCancelRequested: function(id) { backend.cancelTask(id) }
                                onRetryRequested: function(id) { backend.retryTask(id) }
                                onRemoveRequested: function(id) { backend.removeTask(id) }
                                onOpenFileRequested: function(id) { backend.openTaskFile(id) }
                                onRedownloadRequested: function(id) { backend.redownloadTask(id) }
                                onOpenFolderRequested: function(id) { backend.openTaskFolder(id) }
                                onDetailsRequested: function(id) { backend.openTaskDetails(id) }
                                onSettingsRequested: function(id) { backend.openTaskSettings(id) }
                                onCopyUrlRequested: function(id) { backend.copyTaskUrl(id) }
                                onShareRequested: function(id) { backend.btController.share(id) }
                            }

                            footer: Item { width: taskList.width; height: 6 }

                            Text {
                                anchors.centerIn: parent
                                visible: taskList.count === 0
                                text: "队列还是空的\n粘贴链接，分析后开始下载"
                                color: theme.subtle
                                horizontalAlignment: Text.AlignHCenter
                                lineHeight: 1.45
                                font.pixelSize: 14
                            }
                        }
                    }
                }

                AnalysisCard {
                    visible: !window.compactMode
                    Layout.preferredWidth: visible ? 350 : 0
                    Layout.maximumWidth: 420
                    Layout.fillHeight: true
                    theme: window.appTheme
                    result: window.visibleAnalysisResult
                    busy: backend.analysisBusy
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: logsExpanded ? 190 : 44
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
                        Layout.preferredHeight: 43
                        Layout.leftMargin: 14; Layout.rightMargin: 10
                        Text { text: logsExpanded ? "⌄  运行日志" : "›  运行日志"; color: theme.text; font.pixelSize: 13; font.weight: Font.Medium }
                        Text { text: backend.lastLogLine || "日志默认折叠，敏感 URL 会自动脱敏"; color: theme.subtle; font.pixelSize: 11; Layout.fillWidth: true; elide: Text.ElideRight }
                        CheckBox { text: "详细"; checked: backend.verboseLogging; onToggled: backend.setVerboseLogging(checked) }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "复制"; visible: logsExpanded; onClicked: { logText.selectAll(); logText.copy(); logText.deselect() } }
                        PrimaryButton { theme: window.appTheme; compact: true; text: "清空"; visible: logsExpanded; onClicked: backend.clearLogs() }
                        PrimaryButton { theme: window.appTheme; compact: true; text: logsExpanded ? "收起" : "展开"; onClicked: logsExpanded = !logsExpanded }
                    }
                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: logsExpanded ? 1 : 0; color: theme.border }
                    ScrollView {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        visible: logsExpanded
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
                Layout.preferredHeight: 28
                spacing: 16
                Text { text: "等待 " + backend.waitingCount; color: theme.muted; font.pixelSize: 11 }
                Text { text: "下载中 " + backend.activeCount; color: theme.info; font.pixelSize: 11 }
                Text { text: "已完成 " + backend.completedCount; color: theme.success; font.pixelSize: 11 }
                Text { text: "失败 " + backend.failedCount; color: backend.failedCount > 0 ? theme.danger : theme.muted; font.pixelSize: 11 }
                Item { Layout.fillWidth: true }
                Text { text: backend.statusMessage || "就绪"; color: theme.muted; font.pixelSize: 11; elide: Text.ElideRight; Layout.maximumWidth: 500 }
            }
        }
    }

    Component.onCompleted: {
        window.refreshUrlContext()
        window.backend.uiReady()
    }
    onClosing: function(close) {
        window.backend.prepareExit()
        close.accepted = true
    }
}
