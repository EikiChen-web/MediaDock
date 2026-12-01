import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: root
    objectName: "taskDelegate"
    property var backend: null
    required property var theme
    required property string taskId
    required property string title
    property string mediaTitle: ""
    property string author: ""
    required property string site
    required property string status
    property string statusText: ""
    required property real progress
    required property string speed
    required property string sizeText
    required property string eta
    required property string resolution
    property string thumbnail: ""
    property string thumbnailUrl: ""
    property string expectedFilename: ""
    property string finalFilepath: ""
    property bool fileExists: true
    property int currentItem: 0
    property int totalItems: 0
    property string errorMessage: ""
    property string recoveryText: ""
    property string queueKind: "video"
    property string typeSummary: ""
    property bool canStartSeeding: false
    property bool canStopSeeding: false
    property bool stoppingSeeding: false
    property string displayLocation: ""
    property bool selected: false
    focus: selected
    property bool listMode: false
    readonly property bool intersectsTaskViewport: !ListView.view || (y + height > ListView.view.contentY && y < ListView.view.contentY + ListView.view.height)
    readonly property bool active: ["downloading", "merging", "checking", "sharing", "analyzing"].indexOf(status) >= 0
    readonly property bool canCancel: ["pending", "analyzing", "waiting_network", "downloading", "checking", "merging", "paused", "sharing"].indexOf(status) >= 0
    readonly property string displayedPath: displayLocation || finalFilepath || expectedFilename
    readonly property string displayedFilename: (displayedPath || "").replace(/\\/g, "/").split("/").pop()
    readonly property bool hasReason: errorMessage.length > 0 || recoveryText.length > 0 || ((status === "completed" || status === "sharing") && !fileExists)
    Accessible.role: Accessible.Grouping
    Accessible.ignored: !visible || !intersectsTaskViewport
    Accessible.name: (mediaTitle || title) + " · " + (statusText || status)
    Accessible.description: "task_id=" + taskId + ";queue=" + queueKind + ";registered=" + (backend ? backend.queueContainsTask(queueKind, taskId) : "unknown")
    Accessible.id: Accessible.description
    signal selectedRequested(string taskId)
    signal pauseRequested(string taskId)
    signal resumeRequested(string taskId)
    signal startRequested(string taskId)
    signal cancelRequested(string taskId)
    signal retryRequested(string taskId)
    signal removeRequested(string taskId)
    signal openFileRequested(string taskId)
    signal redownloadRequested(string taskId)
    signal openFolderRequested(string taskId)
    signal detailsRequested(string taskId)
    signal settingsRequested(string taskId)
    signal copyUrlRequested(string taskId)
    signal shareRequested(string taskId)
    signal startSeedingRequested(string taskId)
    signal stopSeedingRequested(string taskId)
    signal filesRequested(string taskId)

    implicitHeight: listMode ? (hasReason ? 82 : 64) : 108
    radius: theme.radius
    color: hover.hovered ? theme.cardHover : theme.surface
    border.width: 1
    border.color: selected ? theme.accent : status === "failed" ? theme.danger : theme.border
    HoverHandler { id: hover }
    TapHandler { acceptedButtons: Qt.RightButton; onTapped: { root.forceActiveFocus(); root.selectedRequested(root.taskId); more.open() } }
    Keys.onPressed: function(event) {
        if (root.backend && !root.backend.queueContainsTask(root.queueKind, root.taskId)) return
        if (event.key === Qt.Key_Menu || (event.key === Qt.Key_F10 && (event.modifiers & Qt.ShiftModifier))) {
            more.open(); event.accepted = true
        } else if (event.key === Qt.Key_Delete && !root.active) {
            removeConfirmation.open(); event.accepted = true
        }
    }
    onTaskIdChanged: if (more) more.close()
    RowLayout {
        anchors.fill: parent; anchors.margins: 8; spacing: 10
        Rectangle {
            visible: !root.listMode
            Layout.preferredWidth: root.queueKind === "video" ? 80 : 48
            Layout.preferredHeight: 72
            radius: root.theme.radiusSmall; color: root.theme.surfaceAlt; clip: true
            Image { id: thumbnailImage; objectName: "taskThumbnailImage"; anchors.fill: parent; source: root.queueKind === "video" ? (root.thumbnail || root.thumbnailUrl) : ""; asynchronous: true; cache: true; fillMode: Image.PreserveAspectCrop; visible: status === Image.Ready }
            Text { objectName: "taskThumbnailPlaceholder"; anchors.centerIn: parent; visible: thumbnailImage.status !== Image.Ready; text: root.queueKind === "bt" ? "BT" : root.queueKind === "http" ? "文件" : root.site === "youtube" ? "YT" : root.site === "bilibili" ? "B站" : "WEB"; color: root.theme.subtle; font.pixelSize: 17; font.bold: true }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: root.listMode ? 3 : 6
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text {
                    objectName: "taskMediaTitle"; Layout.fillWidth: true
                    text: root.mediaTitle || root.title || "等待获取标题"; textFormat: Text.PlainText; color: root.theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; elide: Text.ElideRight
                    TapHandler { onTapped: root.selectedRequested(root.taskId) }
                    HoverHandler { id: titleHover }
                    ToolTip.visible: titleHover.hovered; ToolTip.text: root.mediaTitle || root.title
                }
                Text { objectName: "taskStatusBadge"; text: root.statusText || root.status; color: root.status === "failed" ? root.theme.danger : root.status === "completed" ? root.theme.success : root.theme.info; font.pixelSize: 12 }
            }
            ProgressBar {
                objectName: "taskProgress"; Layout.fillWidth: true; Layout.minimumHeight: 12; Layout.preferredHeight: 12; Layout.maximumHeight: 12; padding: 0; from: 0; to: 100; value: Math.max(0, root.progress)
                indeterminate: root.active && root.progress < 0
                background: Rectangle { implicitHeight: 12; radius: 6; color: root.theme.surfaceAlt }
                contentItem: Item {
                    implicitHeight: 12
                    Rectangle { width: parent.width * Math.max(0, Math.min(1, root.progress / 100)); height: parent.height; radius: 6; color: root.status === "failed" ? root.theme.danger : root.theme.accent }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Text { objectName: "taskTypeSummary"; Layout.fillWidth: true; text: root.typeSummary; color: root.theme.muted; font.pixelSize: 11; elide: Text.ElideRight }
                Text { objectName: "taskSpeedText"; text: root.speed || (root.status === "completed" ? "已完成" : root.status === "sharing" ? (root.stoppingSeeding ? "正在停止" : "0 B/s") : root.active ? "速度待更新" : ""); color: root.theme.text; font.pixelSize: 12 }
                Text { text: root.sizeText; color: root.theme.muted; font.pixelSize: 12 }
                Text { text: root.eta && root.status !== "completed" ? "剩余 " + root.eta : ""; color: root.theme.muted; font.pixelSize: 12 }
                Text { visible: root.totalItems > 1; text: root.currentItem + "/" + root.totalItems; color: root.theme.muted; font.pixelSize: 11 }
            }
            RowLayout {
                Layout.fillWidth: true; visible: !root.listMode || root.hasReason
                Text {
                    objectName: "taskFilenameText"; Layout.fillWidth: true; text: root.errorMessage || root.recoveryText || (root.queueKind === "bt" && root.displayedPath ? root.displayedPath : root.displayedFilename); textFormat: Text.PlainText; color: root.errorMessage ? root.theme.danger : root.theme.muted; font.pixelSize: 11; elide: Text.ElideRight
                    HoverHandler { id: reasonHover }
                    ToolTip.visible: reasonHover.hovered; ToolTip.text: text
                }
                Text { objectName: "taskFileMissingWarning"; visible: (root.status === "completed" || root.status === "sharing") && !root.fileExists; text: "文件不存在"; color: root.theme.warning; font.pixelSize: 11 }
            }
        }
        Flow {
            Layout.preferredWidth: root.listMode && root.queueKind !== "bt" ? 152 : 232
            spacing: 6
            PrimaryButton {
                objectName: "taskPrimaryAction"; theme: root.theme; compact: true; primary: true
                text: root.queueKind === "bt" && root.stoppingSeeding ? "停止中…"
                    : root.queueKind === "bt" && root.canStopSeeding ? "停止做种"
                    : root.queueKind === "bt" && root.canStartSeeding ? "开始做种"
                    : root.active ? "暂停" : root.status === "pending" ? "开始" : root.status === "failed" || root.status === "cancelled" ? "重试" : "恢复"
                visible: ["completed", "skipped"].indexOf(root.status) < 0 || root.canStartSeeding || root.canStopSeeding || root.stoppingSeeding
                enabled: !(root.queueKind === "bt" && root.stoppingSeeding)
                onClicked: {
                    if (root.queueKind === "bt" && root.canStopSeeding) root.stopSeedingRequested(root.taskId)
                    else if (root.queueKind === "bt" && root.canStartSeeding) seedConfirmation.open()
                    else if (root.active) root.pauseRequested(root.taskId)
                    else if (root.status === "pending") root.startRequested(root.taskId)
                    else if (root.status === "failed" || root.status === "cancelled") root.retryRequested(root.taskId)
                    else root.resumeRequested(root.taskId)
                }
            }
            PrimaryButton { objectName: "taskFilesButton"; visible: root.queueKind === "bt"; theme: root.theme; compact: true; text: "文件管理"; onClicked: root.filesRequested(root.taskId) }
            PrimaryButton { id: moreButton; objectName: "taskMoreButton"; theme: root.theme; compact: true; implicitHeight: 32; text: "更多 ⋯"; onClicked: more.open()
    Menu {
        id: more
        objectName: "taskMoreMenu"
        // Render in the window overlay, not inside the clipped task ListView.
        parent: Overlay.overlay
        popupType: Popup.Item
        width: Math.min(300, parent ? parent.width - 16 : 300)
        readonly property real visibleItemsHeight: {
            var total = 0
            for (var i = 0; i < count; ++i) {
                var entry = itemAt(i)
                if (entry && entry.visible) total += entry.implicitHeight
            }
            return total
        }
        implicitHeight: visibleItemsHeight + topPadding + bottomPadding
        height: Math.min(implicitHeight, parent ? parent.height - 16 : implicitHeight)
        // mapToItem() does not track ancestor layout translations. Read the
        // live anchor on each opening, after card layout has settled.
        function positionAtButton() {
            if (!parent) return
            var anchor = moreButton.mapToItem(parent, 0, 0)
            x = Math.max(8, Math.min(anchor.x, parent.width - width - 8))
            var below = anchor.y + moreButton.height
            y = Math.max(8, Math.min(below + height <= parent.height - 8 ? below : anchor.y - height,
                                      parent.height - height - 8))
        }
        margins: 8
        focus: true
        contentItem: ListView {
            implicitHeight: more.visibleItemsHeight; model: more.contentModel
            currentIndex: more.currentIndex; clip: true
            interactive: contentHeight > height
            ScrollIndicator.vertical: ScrollIndicator {}
        }
        background: Rectangle { color: root.theme.comboPopupBackground; border.color: root.theme.comboPopupBorder; radius: root.theme.radiusSmall }
        property string boundTaskId: ""
        readonly property string identity: "task_id=" + boundTaskId + ";queue=" + root.queueKind + ";registered=" + (root.backend ? root.backend.queueContainsTask(root.queueKind, boundTaskId) : "unknown")
        onAboutToShow: { boundTaskId = root.taskId; positionAtButton() }
        onOpened: positionAtButton()
        onHeightChanged: if (visible) positionAtButton()
        Connections {
            target: more.parent
            function onWidthChanged() { if (more.visible) more.positionAtButton() }
            function onHeightChanged() { if (more.visible) more.positionAtButton() }
        }
        onClosed: boundTaskId = ""
        function current() { return boundTaskId.length > 0 && boundTaskId === root.taskId && (!root.backend || root.backend.queueContainsTask(root.queueKind, boundTaskId)) }
        TaskMenuItem { objectName: "taskSettingsButton"; text: "任务设置"; onTriggered: if (more.current()) root.settingsRequested(more.boundTaskId) }
        TaskMenuItem { objectName: "taskDetailsButton"; text: "详情"; onTriggered: if (more.current()) root.detailsRequested(more.boundTaskId) }
        TaskMenuItem { objectName: "taskStartSeedingMenuItem"; text: "开始做种"; visible: root.canStartSeeding; enabled: root.canStartSeeding; onTriggered: if (enabled && visible && more.current()) seedConfirmation.open() }
        TaskMenuItem { objectName: "taskStopSeedingMenuItem"; text: "停止做种"; visible: root.canStopSeeding; enabled: root.canStopSeeding; onTriggered: if (enabled && visible && more.current()) root.stopSeedingRequested(more.boundTaskId) }
        TaskMenuItem { objectName: "taskOpenFolderButton"; text: "打开目录"; onTriggered: if (more.current()) root.openFolderRequested(more.boundTaskId) }
        TaskMenuItem { text: "复制 URL（脱敏）"; onTriggered: if (more.current()) root.copyUrlRequested(more.boundTaskId) }
        TaskMenuItem { objectName: "taskCancelMenuItem"; text: "取消任务"; visible: root.canCancel; enabled: root.canCancel; onTriggered: if (enabled && visible && more.current()) root.cancelRequested(more.boundTaskId) }
        TaskMenuItem { text: "从头新下载（保留旧断点）"; visible: root.resolution === "普通文件" && ["failed", "paused", "cancelled"].indexOf(root.status) >= 0; onTriggered: if (visible && more.current()) root.redownloadRequested(more.boundTaskId) }
        TaskMenuItem { objectName: "taskOpenFileButton"; text: "打开文件"; visible: ["普通文件", "BT / 磁力"].indexOf(root.resolution) < 0 && root.status === "completed" && root.finalFilepath.length > 0; enabled: root.fileExists; onTriggered: if (enabled && visible && more.current()) root.openFileRequested(more.boundTaskId) }
        TaskMenuItem { objectName: "taskRedownloadButton"; text: "重新下载"; visible: ["普通文件", "BT / 磁力"].indexOf(root.resolution) < 0 && ["completed", "skipped"].indexOf(root.status) >= 0; onTriggered: if (visible && more.current()) root.redownloadRequested(more.boundTaskId) }
        MenuSeparator { padding: 4; contentItem: Rectangle { implicitHeight: 1; color: root.theme.border } }
        TaskMenuItem { objectName: "taskRemoveMenuItem"; text: "删除任务"; enabled: !root.active; onTriggered: if (enabled && more.current()) removeConfirmation.open() }
    }
            }
            PrimaryButton { objectName: "taskOpenFolderCardButton"; visible: !root.listMode && root.queueKind === "bt" && (root.status === "completed" || root.status === "sharing"); theme: root.theme; compact: true; text: "打开目录"; onClicked: root.openFolderRequested(root.taskId) }
        }
    }
    component TaskMenuItem: MenuItem {
        id: entry
        Accessible.description: more.identity
        implicitHeight: visible ? 36 : 0
        height: visible ? implicitHeight : 0
        contentItem: Text {
            text: entry.text; textFormat: Text.PlainText; verticalAlignment: Text.AlignVCenter
            color: !entry.enabled ? root.theme.comboDisabledText : entry.highlighted ? root.theme.comboHoverText : root.theme.comboItemText
            font: entry.font; elide: Text.ElideRight
        }
        background: Rectangle {
            color: !entry.enabled ? root.theme.comboDisabledBackground : entry.highlighted ? root.theme.comboHoverBackground : root.theme.comboPopupBackground
        }
    }
    Dialog {
        id: removeConfirmation; objectName: "taskRemoveConfirmation"; parent: Overlay.overlay; anchors.centerIn: parent; modal: true; title: "删除任务"
        property string boundTaskId: ""; width: Math.min(440, parent.width - 32); implicitHeight: 220
        standardButtons: Dialog.Yes | Dialog.No
        onOpened: {
            standardButton(Dialog.Yes).text = "删除"
            standardButton(Dialog.No).text = "取消"
            standardButton(Dialog.No).forceActiveFocus()
        }
        contentItem: Text { text: "确认从队列删除此任务记录？已有下载文件和断点不会在此删除。"; color: root.theme.text; wrapMode: Text.Wrap; textFormat: Text.PlainText; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
        onAboutToShow: boundTaskId = root.taskId
        onAccepted: if (boundTaskId && (!root.backend || root.backend.queueContainsTask(root.queueKind, boundTaskId))) root.removeRequested(boundTaskId)
        onClosed: boundTaskId = ""
    }
    Dialog {
        id: seedConfirmation; objectName: "taskSeedConfirmation"; parent: Overlay.overlay; anchors.centerIn: parent; modal: true; title: "开始做种"
        property string boundTaskId: ""; width: Math.min(440, parent.width - 32); implicitHeight: 220
        standardButtons: Dialog.Yes | Dialog.No
        onOpened: {
            standardButton(Dialog.Yes).text = "开始做种"
            standardButton(Dialog.No).text = "取消"
            standardButton(Dialog.Yes).forceActiveFocus()
        }
        contentItem: Text { text: "确认继续分享此任务内容？将仅上传已验证可用的所选数据块并遵循现有网络与限速设置。"; color: root.theme.text; wrapMode: Text.Wrap; textFormat: Text.PlainText; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
        onAboutToShow: boundTaskId = root.taskId
        onAccepted: if (boundTaskId && (!root.backend || root.backend.queueContainsTask(root.queueKind, boundTaskId))) root.startSeedingRequested(boundTaskId)
        onClosed: boundTaskId = ""
    }
}
