import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    objectName: "taskSettingsDialog"
    required property var theme
    required property var backend
    readonly property var details: backend.taskSettings
    readonly property string taskId: details.task_id || ""
    readonly property int generation: details.generation || -1
    readonly property string session: taskId + ":" + generation
    property var choices: []
    property string optionsRevision: ""
    property string boundTask: ""
    property int boundGeneration: -1
    modal: true; title: "任务设置"
    width: Math.min(860, parent.width - 32); height: Math.min(720, parent.height - 32)
    anchors.centerIn: parent; closePolicy: Popup.CloseOnEscape
    function load() {
        boundTask = taskId; boundGeneration = generation; optionsRevision = details.options_revision || ""
        choices = (details.priorities || []).slice()
        confirmProfile.checked = false; confirmSharing.checked = false; tabs.currentIndex = 0; trackerPanel.clearSelection()
        var sp = details.seeding_policy || ({mode: "off", duration_minutes: 0})
        if (sp.mode === "off") taskSeedingPreset.currentIndex = 0
        else if (sp.mode === "continuous") taskSeedingPreset.currentIndex = 4
        else if (sp.duration_minutes === 30) taskSeedingPreset.currentIndex = 1
        else if (sp.duration_minutes === 60) taskSeedingPreset.currentIndex = 2
        else if (sp.duration_minutes === 120) taskSeedingPreset.currentIndex = 3
        else { taskSeedingPreset.currentIndex = 5; taskSeedingMinutesSpin.value = Math.max(1, Number(sp.duration_minutes || 60)) }
        httpConnections.currentIndex = [1, 4, 8].indexOf(details.connections || 4)
        adoptHttpRoute.checked = false
    }
    function taskSeedingPolicyValue() {
        var idx = taskSeedingPreset.currentIndex
        if (idx === 0) return {schema: 1, mode: "off", duration_minutes: 0}
        if (idx === 4) return {schema: 1, mode: "continuous", duration_minutes: 0}
        var mins = idx === 1 ? 30 : idx === 2 ? 60 : idx === 3 ? 120 : taskSeedingMinutesSpin.value
        return {schema: 1, mode: "timed", duration_minutes: Math.max(1, Number(mins))}
    }
    onOpened: load()
    onSessionChanged: if (visible) load()
    onClosed: backend.closeTaskSettings(boundTask, boundGeneration)
    background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: root.theme.radiusLarge }
    contentItem: ColumnLayout {
        spacing: 10
        Text { text: root.details.name || "任务已移除"; textFormat: Text.PlainText; color: root.theme.text; font.pixelSize: 16; elide: Text.ElideMiddle; Layout.fillWidth: true }
        Text { text: "更改仅作用于此任务；全局默认值在全局设置中修改。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        TabBar {
            id: tabs; objectName: "taskSettingsTabs"; visible: root.details.is_bt || false; Layout.fillWidth: true
            TabButton { text: "文件" } TabButton { text: "限速来源" } TabButton { text: "Tracker" } TabButton { text: "BT" }
        }
        StackLayout {
            visible: root.details.is_bt || false; currentIndex: tabs.currentIndex; Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
            ColumnLayout {
                TextEdit { objectName: "taskSettingsDirectory"; text: root.details.directory || ""; readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText; wrapMode: TextEdit.WrapAnywhere; color: root.theme.text; Layout.fillWidth: true }
                Text { text: "下载目录在创建时保留为此任务独占目录。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: root.details.files_editable ? "首次开始前可修改已选文件，点击保存任务设置。" : "任务已经开始，文件选择只读。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                ListView {
                    id: files; objectName: "taskSettingsFiles"; model: root.details.files || []; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; reuseItems: true
                    ScrollBar.vertical: ScrollBar {}
                    delegate: Item {
                        id: fileRow
                        required property var modelData
                        required property int index
                        width: files.width; height: Math.max(38, fileText.implicitHeight + 12)
                        RowLayout {
                            anchors.fill: parent
                            CheckBox { Layout.preferredWidth: 32; checked: !!root.choices[fileRow.modelData.index]; enabled: !!root.details.files_editable && !fileRow.modelData.pad; onClicked: { var changed = root.choices.slice(); changed[fileRow.modelData.index] = checked ? 4 : 0; root.choices = changed } }
                            Text { id: fileText; Layout.fillWidth: true; text: fileRow.modelData.path + " · " + fileRow.modelData.size + " B"; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere; color: root.theme.text }
                        }
                    }
                }
            }
            ColumnLayout {
                spacing: 16
                Text { text: "采用 BT 全局会话限制，含本地节点；0 不限速。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: "全局下载 " + (root.details.effective_download_limit || 0) / 1024 + " KiB/s · 上传 " + (root.details.effective_upload_limit || 0) / 1024 + " KiB/s"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: "历史单任务请求（只读，已采用全局策略）：" + JSON.stringify(root.details.historical_rate_request || {}); color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                PrimaryButton { theme: root.theme; text: "查看全局 BT 限速"; onClicked: root.backend.openSettings("bt") }
                Item { Layout.fillHeight: true }
            }
            BtTrackersPanel { id: trackerPanel; theme: root.theme; backend: root.backend; taskId: root.taskId; generation: root.generation; active: root.visible && tabs.currentIndex === 2; Layout.fillWidth: true; Layout.fillHeight: true }
            ScrollView {
                id: btScroll; clip: true; contentWidth: availableWidth
                ColumnLayout {
                    width: btScroll.availableWidth; spacing: 14
                    Text { text: "创建时 profile：" + ((root.details.creation_profile || {}).mode || "未知"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    Text { text: "本任务 profile：" + ((root.details.profile || {}).mode || "未知"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    Text { objectName: "taskGlobalProfileSummary"; text: "当前全局 profile：" + ((root.details.global_profile || {}).mode || "未知") + "（只读）"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    Text { text: "profile generation：" + ((root.details.profile || {}).generation || "未知"); textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.WrapAnywhere; Layout.fillWidth: true }
                    PrimaryButton { theme: root.theme; text: "查看全局 BT 设置"; onClicked: root.backend.openSettings("bt") }
                    CheckBox { id: confirmProfile; objectName: "taskProfileConsent"; property string confirmedGeneration: ""; visible: !root.details.profile_matches; text: "确认本任务采用当前全局 profile（可能改变出口）"; onToggled: confirmedGeneration = checked ? (root.details.global_profile || {}).generation || "" : "" }
                    PrimaryButton { objectName: "taskAdoptProfile"; theme: root.theme; text: "采用当前全局 profile"; visible: !root.details.profile_matches; enabled: !!root.details.can_adopt && confirmProfile.checked && confirmProfile.confirmedGeneration === (root.details.global_profile || {}).generation; onClicked: { root.backend.adoptTaskProfile(root.taskId, root.generation, confirmProfile.confirmedGeneration, confirmProfile.checked); confirmProfile.checked = false } }
                    Text { text: "存储方式：" + (root.details.layout_mode_text || "自然目录") + " · " + (root.details.save_location || root.details.directory || ""); textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.WrapAnywhere; Layout.fillWidth: true }
                    Text { text: "完成后自动做种策略："; color: root.theme.text; Layout.fillWidth: true }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 8
                        ThemedComboBox {
                            id: taskSeedingPreset; objectName: "taskSeedingPreset"; theme: root.theme
                            Layout.fillWidth: true; enabled: root.details.can_save || false
                            model: ["关闭（完成后停止）", "30 分钟", "1 小时", "2 小时", "持续做种", "自定义时长（分钟）"]
                        }
                        SpinBox {
                            id: taskSeedingMinutesSpin; objectName: "taskSeedingMinutes"
                            visible: taskSeedingPreset.currentIndex === 5
                            enabled: root.details.can_save || false
                            from: 1; to: 10080; value: 60; editable: true
                        }
                    }
                    CheckBox { id: confirmSharing; objectName: "taskSharingConsent"; text: "确认继续分享此任务内容"; enabled: root.details.can_share || false }
                    RowLayout {
                        spacing: 8
                        PrimaryButton { theme: root.theme; text: "继续分享"; enabled: !!root.details.can_share && confirmSharing.checked; onClicked: { root.backend.shareTask(root.taskId, root.generation, confirmSharing.checked); confirmSharing.checked = false } }
                        PrimaryButton { objectName: "taskStopSeedingButton"; theme: root.theme; text: root.details.stopping_seeding ? "正在停止做种…" : "停止做种"; visible: !!root.details.is_sharing; enabled: !!root.details.can_stop_seeding; onClicked: root.backend.stopTaskSeeding(root.taskId) }
                    }
                }
            }
        }
        ColumnLayout {
            visible: root.details.is_http || false; Layout.fillWidth: true; Layout.fillHeight: true; spacing: 14
            Text { text: "普通文件 · 任务参数"; color: root.theme.text }
            Text { text: "采用普通下载整体限速：" + (root.details.effective_download_limit || 0) / 1024 + " KiB/s（0 不限速）"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
            Text { text: "历史单任务请求（只读，已采用全局策略）：" + JSON.stringify(root.details.historical_rate_request || {}); color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "查看普通下载限速"; onClicked: root.backend.openSettings("file") }
            Text { text: "单文件连接数"; color: root.theme.muted }
            ThemedComboBox { id: httpConnections; objectName: "httpTaskConnections"; theme: root.theme; model: ["1", "4", "8"]; enabled: root.details.can_save || false }
            TextEdit { text: root.details.directory || ""; readOnly: true; selectByMouse: true; color: root.theme.text; textFormat: TextEdit.PlainText; wrapMode: TextEdit.WrapAnywhere; Layout.fillWidth: true }
            Text { text: "目标与断点目录在创建时绑定。更改连接数前请暂停并等待停止确认；整体限速在全局设置修改。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
            Text { text: "本任务网络策略：" + ((root.details.network || {}).mode || "未知"); color: root.theme.text }
            CheckBox { id: adoptHttpRoute; objectName: "httpTaskAdoptRoute"; property string revision: ""; text: "确认本任务采用当前全局网络策略"; enabled: root.details.can_save || false; onToggled: revision = checked ? root.backend.httpRouteRevision : "" }
            PrimaryButton { theme: root.theme; text: "查看全局网络设置"; onClicked: root.backend.openSettings("network") }
            Item { Layout.fillHeight: true }
        }
        Text { visible: !root.details.is_bt && !root.details.is_http; text: root.details.summary || "任务已移除"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Item { visible: !root.details.is_bt && !root.details.is_http; Layout.fillHeight: true }
        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            PrimaryButton { objectName: "httpTaskSettingsSave"; theme: root.theme; primary: true; text: "保存任务设置"; visible: root.details.is_http || false; enabled: root.details.can_save || false; onClicked: {
                if (root.backend.saveHttpTaskSettings(root.boundTask, root.boundGeneration, root.optionsRevision,
                    {connections: Number(httpConnections.currentText),
                     adopt_route: adoptHttpRoute.checked, route_revision: adoptHttpRoute.revision})) root.load()
            } }
            PrimaryButton { objectName: "taskSettingsSave"; theme: root.theme; primary: true; text: "保存任务设置"; visible: !!root.details.is_bt && (tabs.currentIndex === 0 || tabs.currentIndex === 3); enabled: root.details.can_save || false; onClicked: {
                if (root.backend.saveTaskSettings(root.boundTask, root.boundGeneration, root.optionsRevision,
                    {priorities: root.choices, seeding_policy: root.taskSeedingPolicyValue()})) root.load()
            } }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
