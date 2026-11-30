import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ListView {
    id: root
    required property var backend
    required property var theme
    required property string workspaceKind
    property string selectedTaskId: backend.workspaceSelection(workspaceKind)
    property string viewMode: backend.taskViews[workspaceKind] || "cards"
    objectName: workspaceKind + "TaskList"
    Accessible.role: Accessible.Grouping
    Accessible.name: "任务队列 · " + workspaceKind
    Accessible.id: objectName
    clip: true
    spacing: viewMode === "list" ? 3 : 8
    reuseItems: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { }
    delegate: TaskDelegate {
        required property var model
        width: root.width - (root.ScrollBar.vertical.visible ? 14 : 0)
        theme: root.theme
        backend: root.backend
        listMode: root.viewMode === "list"
        taskId: model.taskId; title: model.title; mediaTitle: model.mediaTitle
        author: model.author; site: model.site; status: model.status; statusText: model.statusText
        progress: model.progress; speed: model.speed; sizeText: model.sizeText; eta: model.eta
        resolution: model.resolution; thumbnail: model.thumbnail; thumbnailUrl: model.thumbnailUrl
        expectedFilename: model.expectedFilename; finalFilepath: model.finalFilepath
        fileExists: model.fileExists; currentItem: model.currentItem; totalItems: model.totalItems
        errorMessage: model.errorMessage; recoveryText: model.recoveryText
        queueKind: model.queueKind; typeSummary: model.typeSummary
        canStartSeeding: model.canStartSeeding || false
        canStopSeeding: model.canStopSeeding || false
        stoppingSeeding: model.stoppingSeeding || false
        displayLocation: model.displayLocation || ""
        selected: root.selectedTaskId === taskId
        onSelectedRequested: function(id) { root.selectedTaskId = id; root.backend.selectWorkspaceTask(root.workspaceKind, id) }
        onPauseRequested: function(id) { root.backend.pauseTask(id) }
        onResumeRequested: function(id) { root.backend.resumeTask(id) }
        onStartRequested: function(id) { root.backend.startTask(id) }
        onCancelRequested: function(id) { root.backend.cancelTask(id) }
        onRetryRequested: function(id) { root.backend.retryTask(id) }
        onRemoveRequested: function(id) { root.backend.removeTask(id) }
        onOpenFileRequested: function(id) { root.backend.openTaskFile(id) }
        onRedownloadRequested: function(id) { root.backend.redownloadTask(id) }
        onOpenFolderRequested: function(id) { root.backend.openTaskFolder(id) }
        onDetailsRequested: function(id) { root.backend.openTaskDetails(id) }
        onSettingsRequested: function(id) { root.backend.openTaskSettings(id) }
        onCopyUrlRequested: function(id) { root.backend.copyTaskUrl(id) }
        onShareRequested: function(id) { root.backend.btController.share(id) }
        onStartSeedingRequested: function(id) { root.backend.startTaskSeeding(id) }
        onStopSeedingRequested: function(id) { root.backend.stopTaskSeeding(id) }
        onFilesRequested: function(id) { root.backend.btController.openFiles(id) }
    }
    footer: Item { width: root.width; height: 6 }
    Text {
        anchors.centerIn: parent; visible: root.count === 0
        text: "此工作区还没有任务"; color: root.theme.subtle; font.pixelSize: 14
    }
}
