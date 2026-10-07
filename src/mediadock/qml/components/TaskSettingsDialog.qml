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
        choices = (details.priorities || []).slice(); down.value = (details.download_limit || 0) / 1024; up.value = (details.upload_limit || 0) / 1024
        confirmProfile.checked = false; confirmSharing.checked = false; tabs.currentIndex = 0; trackerPanel.clearSelection()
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
            TabButton { text: "文件" } TabButton { text: "速度" } TabButton { text: "Tracker" } TabButton { text: "BT" }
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
                    delegate: CheckDelegate {
                        id: fileRow
                        required property var modelData
                        required property int index
                        width: files.width; height: Math.max(38, fileText.implicitHeight + 12)
                        checked: !!root.choices[index]; enabled: !!root.details.files_editable && !modelData.pad
                        onClicked: { var changed = root.choices.slice(); changed[index] = checked ? 4 : 0; root.choices = changed }
                        contentItem: Text { id: fileText; text: fileRow.modelData.path + " · " + fileRow.modelData.size + " B"; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere; color: root.theme.text; leftPadding: 34 }
                    }
                }
            }
            ColumnLayout {
                spacing: 16
                Text { text: "单任务限速（KiB/s，0 不限速）"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                GridLayout {
                    columns: 2
                    Text { text: "下载"; color: root.theme.text } SpinBox { id: down; objectName: "taskDownloadLimit"; from: 0; to: 1048576; editable: true; enabled: root.details.can_save || false }
                    Text { text: "上传"; color: root.theme.text } SpinBox { id: up; objectName: "taskUploadLimit"; from: 0; to: 1048576; editable: true; enabled: root.details.can_save || false }
                }
                Text { text: root.details.can_save ? "保存后在开始 / 恢复时生效。" : "请先暂停任务并等待保存完成，再修改限速。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Item { Layout.fillHeight: true }
            }
            BtTrackersPanel { id: trackerPanel; theme: root.theme; backend: root.backend; taskId: root.taskId; generation: root.generation; Layout.fillWidth: true; Layout.fillHeight: true }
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
                    Text { text: "所选内容完成后默认停止分享；手动分享保持现有的所选内容 / 完整 seed 语义。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    CheckBox { id: confirmSharing; objectName: "taskSharingConsent"; text: "确认继续分享此任务内容"; enabled: root.details.can_share || false }
                    PrimaryButton { theme: root.theme; text: "继续分享"; enabled: !!root.details.can_share && confirmSharing.checked; onClicked: { root.backend.shareTask(root.taskId, root.generation, confirmSharing.checked); confirmSharing.checked = false } }
                }
            }
        }
        Text { visible: !root.details.is_bt; text: root.details.summary || "任务已移除"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Item { visible: !root.details.is_bt; Layout.fillHeight: true }
        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            PrimaryButton { objectName: "taskSettingsSave"; theme: root.theme; primary: true; text: "保存任务设置"; visible: !!root.details.is_bt && tabs.currentIndex < 2; enabled: root.details.can_save || false; onClicked: {
                if (root.backend.saveTaskSettings(root.boundTask, root.boundGeneration, root.optionsRevision,
                    {priorities: root.choices, download_limit: down.value * 1024, upload_limit: up.value * 1024})) root.load()
            } }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
