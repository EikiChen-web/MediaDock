import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "concurrencySettingsPane"
    required property var theme
    required property var backend
    property var original: ({})
    readonly property bool valid: bt.value + files.value + video.value <= 16
    function load() {
        original = backend.concurrencySettings
        bt.value = original.bt; files.value = original.file; video.value = original.video
    }
    function policy(btPolicy) {
        return {schema: 1, mode: "independent", bt: bt.value, file: files.value, video: video.value,
            rotation: btPolicy.rotation, rotation_seconds: btPolicy.rotation_seconds, independent_confirmed: true}
    }
    spacing: 12
    Text { text: root.backend.concurrencyUsage; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    GridLayout {
        columns: 2; Layout.fillWidth: true
        Text { text: "视频并发"; color: root.theme.text }
        SpinBox { id: video; objectName: "videoConcurrency"; from: 1; to: 8; editable: true }
        Text { text: "普通文件并发"; color: root.theme.text }
        SpinBox { id: files; objectName: "fileConcurrency"; from: 1; to: 8; editable: true }
        Text { text: "BT 并发"; color: root.theme.text }
        SpinBox { id: bt; objectName: "btConcurrency"; from: 1; to: 8; editable: true }
    }
    Text { text: "分类合计 " + (bt.value + files.value + video.value) + " / 16 · 三类任务各用自己的并发额度"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text { text: "任务并发不等于单文件连接数。下调上限会等待活动任务减少；停止未确认仍占名额。更改后点击保存设置。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    PrimaryButton { objectName: "generalLastSetting"; theme: root.theme; text: "恢复推荐并发值"; onClicked: { bt.value = 4; files.value = 2; video.value = 1 } }
}
