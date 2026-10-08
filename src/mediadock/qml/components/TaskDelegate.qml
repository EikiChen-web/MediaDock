import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: root
    objectName: "taskDelegate"
    property var backend: null
    readonly property bool intersectsTaskViewport: !ListView.view ||
        (y + height > ListView.view.contentY && y < ListView.view.contentY + ListView.view.height)
    Accessible.role: Accessible.Grouping
    Accessible.ignored: !visible || !intersectsTaskViewport
    Accessible.name: (mediaTitle || title) + " · " + (statusText || status)
    Accessible.description: "task_id=" + taskId + ";queue=" + queueKind + ";registered=" +
                            (backend ? backend.queueContainsTask(queueKind, taskId) : "unknown")
    Accessible.id: "task_id=" + taskId + ";queue=" + queueKind + ";registered=" +
                           (backend ? backend.queueContainsTask(queueKind, taskId) : "unknown")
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
    property bool selected: false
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

    function basename(path) {
        var normalized = (path || "").replace(/\\/g, "/")
        var separator = normalized.lastIndexOf("/")
        return separator >= 0 ? normalized.substring(separator + 1) : normalized
    }

    readonly property string displayedPath: finalFilepath || expectedFilename
    readonly property string displayedFilename: basename(displayedPath)

    implicitHeight: 156 + Math.max(0, taskActions.implicitHeight - 30)
    radius: theme.radius
    color: mouse.hovered ? theme.cardHover : theme.surface
    border.width: 1
    border.color: selected ? theme.accent : status === "failed" ? Qt.rgba(theme.danger.r, theme.danger.g, theme.danger.b, 0.55) : theme.border
    Behavior on color { ColorAnimation { duration: 140 } }

    HoverHandler { id: mouse }

    RowLayout {
        anchors.fill: parent
        anchors.margins: 14
        spacing: 14

        Rectangle {
            Layout.preferredWidth: root.queueKind === "video" ? (root.width < 820 ? 90 : 150) : 56
            Layout.fillHeight: true
            Layout.maximumHeight: 96
            radius: theme.radiusSmall
            color: theme.surfaceAlt
            clip: true
            Image {
                id: thumbnailImage
                objectName: "taskThumbnailImage"
                anchors.fill: parent
                source: root.queueKind === "video" ? (root.thumbnail || root.thumbnailUrl) : ""
                asynchronous: true
                cache: true
                fillMode: Image.PreserveAspectCrop
                visible: status === Image.Ready
            }
            Text {
                objectName: "taskThumbnailPlaceholder"
                anchors.centerIn: parent
                visible: thumbnailImage.status !== Image.Ready
                text: root.queueKind === "bt" ? "BT" : root.queueKind === "http" ? "文件" : root.site === "youtube" ? "YT" : root.site === "bilibili" ? "B站" : "WEB"
                color: theme.subtle
                font.pixelSize: 18
                font.weight: Font.Bold
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 7

            RowLayout {
                Layout.fillWidth: true
                spacing: 9
                Text {
                    objectName: "taskMediaTitle"
                    TapHandler { onTapped: root.selectedRequested(root.taskId) }
                    Layout.fillWidth: true
                    text: root.mediaTitle || root.title || "等待获取标题"
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                    elide: Text.ElideRight
                }
                Rectangle {
                    implicitWidth: stateText.implicitWidth + 16
                    implicitHeight: 24
                    radius: 12
                    color: Qt.rgba(statusColor.r, statusColor.g, statusColor.b, 0.14)
                    property color statusColor: root.status === "completed" ? theme.success
                                              : root.status === "failed" ? theme.danger
                                              : root.status === "waiting_network" ? theme.warning
                                              : root.status === "downloading" || root.status === "merging" ? theme.info
                                              : theme.muted
                    Text {
                        id: stateText
                        objectName: "taskStatusBadge"
                        anchors.centerIn: parent
                        text: root.statusText || (root.resolution === "BT / 磁力" && root.status === "completed" ? "所选内容已完成" : ({pending:"等待", analyzing:"分析中", waiting_network:"等待网络", downloading:"下载中", checking:"校验中", sharing:"分享中", merging:"合并中", paused:"已暂停", completed:"已完成", failed:"失败", cancelled:"已取消", skipped:"已跳过"})[root.status] || root.status)
                        color: parent.statusColor
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { visible: root.queueKind === "video"; text: root.site === "youtube" ? "YouTube" : root.site === "bilibili" ? "Bilibili" : "通用站点"; color: theme.muted; font.pixelSize: 12 }
                Text { visible: root.queueKind === "video" && root.author.length > 0; text: root.author; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; Layout.maximumWidth: 180 }
                Text { visible: root.queueKind === "video"; text: root.resolution || "原始最高"; color: theme.muted; font.pixelSize: 12 }
                Text { objectName: "taskTypeSummary"; text: root.typeSummary; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; Layout.maximumWidth: 280 }
                Text { visible: root.totalItems > 1; text: root.currentItem + " / " + root.totalItems; color: theme.muted; font.pixelSize: 12 }
                Item { Layout.fillWidth: true }
                Text { text: root.speed || "—"; color: theme.text; font.pixelSize: 12 }
                Text { text: root.sizeText || "—"; color: theme.muted; font.pixelSize: 12 }
                Text { text: root.eta ? "ETA " + root.eta : ""; color: theme.muted; font.pixelSize: 12 }
            }

            ProgressBar {
                Layout.fillWidth: true
                from: 0
                to: 100
                value: Math.max(0, root.progress)
                indeterminate: (root.status === "downloading" || root.status === "merging") && root.progress < 0
                background: Rectangle { implicitHeight: 6; radius: 3; color: theme.surfaceAlt }
                contentItem: Item {
                    implicitHeight: 6
                    Rectangle {
                        width: parent.width * Math.max(0, Math.min(1, (root.progress >= 0 ? root.progress : 0) / 100))
                        height: parent.height
                        radius: 3
                        color: root.status === "failed" ? theme.danger : theme.accent
                        Behavior on width { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                    }
                }
            }

            RowLayout {
                id: details
                Layout.fillWidth: true
                spacing: 8
                Text {
                    id: secondaryInfo
                    objectName: "taskFilenameText"
                    Layout.fillWidth: true
                    text: root.errorMessage || root.recoveryText || root.displayedFilename
                    textFormat: Text.PlainText
                    visible: text.length > 0
                    color: root.errorMessage.length > 0 ? theme.danger : theme.muted
                    font.pixelSize: 11
                    elide: root.errorMessage.length > 0 ? Text.ElideRight : Text.ElideMiddle
                    ToolTip.visible: filenameHover.hovered && root.errorMessage.length === 0 && root.displayedPath.length > 0
                    ToolTip.text: root.displayedPath
                    HoverHandler { id: filenameHover }
                }
                Text {
                    objectName: "taskFileMissingWarning"
                    visible: root.status === "completed" && !root.fileExists
                    text: "⚠ 文件不存在"
                    color: theme.warning
                    font.pixelSize: 11
                    font.weight: Font.DemiBold
                }
                Item { Layout.fillWidth: !secondaryInfo.visible }
            }
            Flow {
                id: taskActions
                Layout.fillWidth: true
                spacing: 6
                PrimaryButton { objectName: "taskPrimaryAction"; theme: root.theme; compact: true;
                    readonly property bool active: ["downloading", "merging", "checking", "sharing", "analyzing"].indexOf(root.status) >= 0
                    text: active ? "暂停" : root.status === "pending" ? "开始" : "恢复"; visible: ["completed", "skipped", "failed", "cancelled"].indexOf(root.status) < 0
                    onClicked: active ? root.pauseRequested(root.taskId) : root.status === "pending" ? root.startRequested(root.taskId) : root.resumeRequested(root.taskId) }
                PrimaryButton { objectName: "taskOpenFolderButton"; theme: root.theme; compact: true; text: "打开目录"; onClicked: root.openFolderRequested(root.taskId) }
                PrimaryButton { objectName: "taskSettingsButton"; theme: root.theme; compact: true; text: "⚙ 任务设置"; onClicked: root.settingsRequested(root.taskId) }
                PrimaryButton { objectName: "taskDetailsButton"; theme: root.theme; compact: true; text: "详情"; onClicked: root.detailsRequested(root.taskId) }
                PrimaryButton {
                    objectName: "taskMoreButton"; theme: root.theme; compact: true; text: "⋯"; onClicked: more.open()
                    Menu {
                        id: more
                        MenuItem { text: "复制 URL（脱敏）"; onTriggered: root.copyUrlRequested(root.taskId) }
                        MenuItem { text: "取消任务"; visible: ["pending", "analyzing", "waiting_network", "downloading", "merging", "paused"].indexOf(root.status) >= 0; onTriggered: root.cancelRequested(root.taskId) }
                        MenuItem { text: "重试"; visible: root.status === "failed" || root.status === "cancelled"; onTriggered: root.retryRequested(root.taskId) }
                        MenuItem { text: "从头新下载（保留旧断点）"; visible: root.resolution === "普通文件" && ["failed", "paused", "cancelled"].indexOf(root.status) >= 0; onTriggered: root.redownloadRequested(root.taskId) }
                        MenuItem { objectName: "taskOpenFileButton"; text: "打开文件"; visible: ["普通文件", "BT / 磁力"].indexOf(root.resolution) < 0 && root.status === "completed" && root.finalFilepath.length > 0; enabled: root.fileExists; onTriggered: root.openFileRequested(root.taskId) }
                        MenuItem { objectName: "taskRedownloadButton"; text: "重新下载"; visible: ["普通文件", "BT / 磁力"].indexOf(root.resolution) < 0 && (root.status === "completed" || root.status === "skipped"); onTriggered: root.redownloadRequested(root.taskId) }
                        MenuSeparator {}
                        MenuItem { objectName: "taskRemoveMenuItem"; text: "删除任务"; visible: ["downloading", "merging", "analyzing"].indexOf(root.status) < 0; onTriggered: removeConfirmation.open() }
                    }
                }
            }
        }
    }
    Dialog {
        id: removeConfirmation; parent: Overlay.overlay; anchors.centerIn: parent; modal: true; title: "删除任务"
        objectName: "taskRemoveConfirmation"
        property string boundTaskId: ""
        width: Math.min(440, parent.width - 32)
        implicitHeight: 220
        standardButtons: Dialog.Yes | Dialog.No
        contentItem: Text { text: "确认删除此任务？现有下载文件与断点保持原处理规则。"; color: root.theme.text; wrapMode: Text.Wrap; textFormat: Text.PlainText; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
        onAboutToShow: boundTaskId = root.taskId
        onAccepted: if (boundTaskId) root.removeRequested(boundTaskId)
        onClosed: boundTaskId = ""
    }
}
