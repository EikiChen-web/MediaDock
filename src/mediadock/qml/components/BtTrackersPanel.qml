import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "btTrackersPanel"
    required property var theme
    required property var backend
    required property string taskId
    required property int generation
    property bool active: visible
    readonly property var snapshot: backend.taskTrackers.task_id === taskId ? backend.taskTrackers : ({})
    readonly property bool canEdit: snapshot.editable === true
    property string selectedTrackerId: ""
    property string selectionTaskId: ""
    property int selectionRevision: -1
    readonly property int currentIndex: list.currentIndex
    readonly property bool validSelection: selectedTrackerId.length > 0 && selectionTaskId === taskId
        && selectionRevision === snapshot.revision && backend.taskTrackerModel.indexForId(selectedTrackerId) >= 0
    property bool sortByUrl: false
    property real nowSeconds: Date.now() / 1000
    function announceTime(value) {
        if (value == null || !isFinite(value)) return "未知"
        var seconds = Math.ceil(value - nowSeconds)
        if (seconds <= 0) return "现在可以通告"
        return "等待 " + (seconds < 60 ? seconds + " 秒" : Math.ceil(seconds / 60) + " 分钟")
            + "（" + new Date(value * 1000).toLocaleTimeString() + "）"
    }
    Timer { interval: 1000; repeat: true; running: root.active && list.count > 0
        onRunningChanged: if (running) root.nowSeconds = Date.now() / 1000
        onTriggered: root.nowSeconds = Date.now() / 1000 }
    onSortByUrlChanged: backend.taskTrackerModel.setSorted(sortByUrl)
    onActiveChanged: backend.setTaskTrackerVisible(taskId, generation, active)
    Component.onCompleted: backend.setTaskTrackerVisible(taskId, generation, active)
    function clearSelection() { selectedTrackerId = ""; selectionTaskId = ""; selectionRevision = -1; list.currentIndex = -1 }
    function selectTracker(identity) {
        if (backend.taskTrackerModel.indexForId(identity) < 0) { clearSelection(); return }
        selectionTaskId = taskId; selectionRevision = snapshot.revision; selectedTrackerId = identity
        list.currentIndex = backend.taskTrackerModel.indexForId(identity)
    }
    function reconcileSelection() {
        if (selectionTaskId !== taskId || backend.taskTrackerModel.indexForId(selectedTrackerId) < 0) { clearSelection(); return }
        selectionRevision = snapshot.revision
        list.currentIndex = backend.taskTrackerModel.indexForId(selectedTrackerId)
    }
    function editSelection() {
        if (!validSelection || !snapshot.editable) return
        var fullUrl = backend.taskTrackerUrl(taskId, generation, snapshot.revision, selectedTrackerId)
        if (!fullUrl) return
        editor.begin("edit", selectedTrackerId, fullUrl)
    }
    onSnapshotChanged: reconcileSelection()
    Connections { target: root.backend.taskTrackerModel; function onChanged() { Qt.callLater(root.reconcileSelection) } }
    onGenerationChanged: { clearSelection(); editor.close(); sourceDialog.close(); disclose.checked = false }
    onVisibleChanged: if (!visible) { editor.close(); sourceDialog.close(); clearSelection(); disclose.checked = false }
    spacing: 8
    Text { text: root.snapshot.application || "没有 Tracker 信息"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text { text: root.snapshot.private ? "Private torrent：授权 Tracker 只读，编辑、删除与公共来源应用已禁用。" : !root.snapshot.editable ? "当前不可修改；未知 Magnet 需要公开声明及 Tracker 披露确认。" : "点击整行选择；地址文字可复制。路径及查询默认隐藏，编辑窗口显示完整原地址。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    ListView {
        id: list; objectName: "trackerList"; currentIndex: -1
        Accessible.role: Accessible.Grouping
        Accessible.name: "Tracker 列表"
        Accessible.id: objectName
        Layout.minimumHeight: 120; Layout.fillHeight: true; Layout.fillWidth: true; clip: true; reuseItems: true
        model: root.backend.taskTrackerModel
        ScrollBar.vertical: ScrollBar {}
        delegate: ItemDelegate {
            id: row
            required property var tracker
            readonly property var modelData: tracker
            objectName: "trackerRow_" + modelData.id
            readonly property bool selected: root.validSelection && root.selectedTrackerId === modelData.id
            readonly property bool intersectsTrackerViewport: y + height > list.contentY && y < list.contentY + list.height
            Accessible.ignored: !root.active || !visible || !intersectsTrackerViewport
            Accessible.selectable: true
            Accessible.selected: selected
            width: list.width; height: Math.max(82, rowText.implicitHeight + 16); padding: 8; hoverEnabled: true
            onClicked: root.selectTracker(modelData.id)
            TapHandler { onPressedChanged: if (pressed) root.selectTracker(row.modelData.id) }
            background: Rectangle {
                objectName: "trackerRowBackground_" + row.modelData.id
                color: row.selected ? root.theme.comboSelectedBackground : row.hovered ? root.theme.cardHover : root.theme.surface
                border.color: row.selected ? root.theme.accent : root.theme.border; border.width: row.selected ? 2 : 1; radius: root.theme.radiusSmall
            }
            contentItem: RowLayout {
                Text { text: row.selected ? "●" : "○"; color: row.selected ? root.theme.comboSelectedText : root.theme.muted }
                TextEdit {
                    id: rowText; objectName: "trackerRowText_" + row.modelData.id
                    Layout.fillWidth: true; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; textFormat: TextEdit.PlainText
                    text: row.modelData.label + "\n" + ({original: "原始", manual: "手动", imported: "来源"})[row.modelData.source]
                        + " · 层级 " + row.modelData.tier + " · " + row.modelData.state
                        + "\n最后错误：" + (row.modelData.error_code == null ? "暂无错误记录" : root.backend.displayCode("failure", row.modelData.error_category || "unknown") + ":" + row.modelData.error_code)
                        + " · 下次允许通告：" + root.announceTime(row.modelData.next_allowed)
                    color: row.selected ? root.theme.comboSelectedText : root.theme.text; selectionColor: root.theme.accent; selectedTextColor: "white"
                    TapHandler {
                        acceptedButtons: Qt.LeftButton | Qt.RightButton
                        gesturePolicy: TapHandler.DragThreshold
                        onPressedChanged: if (pressed) root.selectTracker(row.modelData.id)
                    }
                }
            }
        }
        Keys.onUpPressed: if (currentIndex > 0) root.selectTracker(root.backend.taskTrackerModel.rowAt(currentIndex - 1).id)
        Keys.onDownPressed: if (currentIndex + 1 < count) root.selectTracker(root.backend.taskTrackerModel.rowAt(currentIndex + 1).id)
    }
    Flow {
        Layout.fillWidth: true; spacing: 8
        PrimaryButton { objectName: "trackerAdd"; theme: root.theme; text: "添加"; enabled: root.snapshot.editable || false; onClicked: editor.begin("add", "", "") }
        PrimaryButton { objectName: "trackerEdit"; theme: root.theme; text: "编辑"; enabled: root.canEdit && root.validSelection; onClicked: root.editSelection() }
        PrimaryButton { objectName: "trackerDelete"; theme: root.theme; text: "删除"; enabled: root.canEdit && root.validSelection; onClicked: root.backend.editTaskTracker(root.taskId, root.generation, root.snapshot.revision, "delete", root.selectedTrackerId, "") }
        PrimaryButton { objectName: "trackerRestore"; theme: root.theme; text: "恢复原始"; enabled: root.snapshot.editable || false; onClicked: root.backend.editTaskTracker(root.taskId, root.generation, root.snapshot.revision, "restore", "", "") }
        PrimaryButton { objectName: "trackerAnnounce"; theme: root.theme; text: "重新通告"; enabled: root.snapshot.can_announce || false; onClicked: root.backend.announceTaskTrackers(root.taskId, root.generation, root.snapshot.revision) }
        PrimaryButton { objectName: "taskSourceEntry"; theme: root.theme; text: "从来源添加"; enabled: root.canEdit; onClicked: sourceDialog.open() }
        PrimaryButton { objectName: "trackerSort"; theme: root.theme; compact: true; text: root.sortByUrl ? "原始顺序" : "按地址排序"; onClicked: root.sortByUrl = !root.sortByUrl }
    }
    Text { objectName: "trackerSelectionHint"; visible: root.canEdit && !root.validSelection; text: "先选择一行 Tracker，才能编辑或删除。"; color: root.theme.muted; Layout.fillWidth: true; wrapMode: Text.Wrap }
    Dialog {
        id: sourceDialog; objectName: "taskTrackerSourceDialog"
        parent: Overlay.overlay; anchors.centerIn: parent; title: "从来源添加 Tracker"; modal: true; closePolicy: Popup.CloseOnEscape
        width: Math.min(680, parent.width - 32); height: Math.min(300, parent.height - 32)
        onOpened: disclose.checked = false
        background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: root.theme.radius }
        contentItem: ColumnLayout {
    Text { text: "选择已保存的来源；添加仅作用于当前任务。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    RowLayout {
        Layout.fillWidth: true
        ThemedComboBox { id: sources; objectName: "taskTrackerSource"; theme: root.theme; Layout.fillWidth: true; model: root.backend.btImports.sources.map(s => s.label); enabled: root.snapshot.editable || false; onActivated: disclose.checked = false; onModelChanged: disclose.checked = false }
        PrimaryButton { theme: root.theme; compact: true; text: "管理来源"; onClicked: root.backend.openSettings("bt") }
    }
    CheckBox { id: disclose; objectName: "taskSourceConsent"; text: "确认向此来源的 Tracker 披露本任务内容身份"; enabled: root.canEdit && !root.snapshot.private }
    PrimaryButton { objectName: "taskApplySource"; theme: root.theme; text: "应用来源到本任务"; enabled: root.canEdit && !root.snapshot.private && disclose.checked && sources.currentIndex >= 0; onClicked: {
        var values = root.backend.btImports.sources
        if (values[sources.currentIndex] && root.backend.applyTaskTrackerSource(root.taskId, root.generation, values[sources.currentIndex].id, disclose.checked)) { disclose.checked = false; sourceDialog.close() }
    } }
    Text { objectName: "taskSourceStatus"; text: root.backend.btImports.message; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Item { Layout.fillHeight: true }
    PrimaryButton { theme: root.theme; text: "关闭"; Layout.alignment: Qt.AlignRight; onClicked: sourceDialog.close() }
        }
    }
    Dialog {
        id: editor; objectName: "trackerEditor"
        parent: Overlay.overlay; anchors.centerIn: parent; modal: true; closePolicy: Popup.CloseOnEscape
        width: Math.min(700, parent.width - 36); height: Math.min(360, parent.height - 36)
        property string action: "add"
        property string identity: ""
        property string boundTask: ""
        property int boundGeneration: -1
        property int boundRevision: -1
        property string saveError: ""
        title: action === "edit" ? "编辑 Tracker" : "添加 Tracker"
        function begin(operation, trackerId, text) {
            action = operation; identity = trackerId; boundTask = root.taskId; boundGeneration = root.generation; boundRevision = root.snapshot.revision
            saveError = ""; input.text = text; open(); input.forceActiveFocus()
        }
        onClosed: { input.text = ""; saveError = "" }
        background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: root.theme.radius }
        contentItem: ColumnLayout {
            Text { text: editor.action === "edit" ? "完整原 Tracker URL；保存后等待运行配置确认。" : "完整 Tracker URL，可粘贴多行。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
            ScrollView { Layout.fillWidth: true; Layout.fillHeight: true; TextArea { id: input; objectName: "trackerInput"; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; placeholderText: "http://… / https://… / udp://…" } }
            Text { text: editor.saveError; visible: text.length > 0; color: root.theme.danger; textFormat: Text.PlainText; wrapMode: Text.Wrap; Layout.fillWidth: true }
            RowLayout {
                Item { Layout.fillWidth: true }
                PrimaryButton { theme: root.theme; text: "取消"; onClicked: editor.close() }
                PrimaryButton { objectName: "trackerEditorSave"; theme: root.theme; primary: true; text: "保存"; enabled: root.canEdit && input.text.trim().length > 0 && editor.boundTask === root.taskId && editor.boundGeneration === root.generation && editor.boundRevision === root.snapshot.revision;
                    onClicked: {
                        if (root.backend.editTaskTracker(editor.boundTask, editor.boundGeneration, editor.boundRevision, editor.action, editor.identity, input.text)) editor.close()
                        else editor.saveError = "修改未确认保存，请检查地址格式、资源公开确认或任务状态。"
                    } }
            }
        }
    }
}
