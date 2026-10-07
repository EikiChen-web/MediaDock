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
        rotation.checked = original.rotation; seconds.value = original.rotation_seconds
    }
    function policy() {
        return {schema: 1, mode: "independent", bt: bt.value, file: files.value, video: video.value,
            rotation: rotation.checked, rotation_seconds: seconds.value, independent_confirmed: true}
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
    Text { text: "分类合计 " + (bt.value + files.value + video.value) + " / 16 · BT checking concurrency：1（安全合同）"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    CheckBox { id: rotation; objectName: "waitingPeersRotation"; text: "waiting_peers：无节点时轮换排队 BT" }
    RowLayout {
        Text { text: "连续等待时间（秒）"; color: root.theme.text }
        SpinBox { id: seconds; objectName: "rotationSeconds"; from: 120; to: 3600; stepSize: 30; editable: true; enabled: rotation.checked }
    }
    Text { text: "任务并发不等于单文件连接数。下调上限会等待活动任务减少；停止未确认仍占名额。更改后点击保存设置。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    PrimaryButton { objectName: "downloadsLastSetting"; theme: root.theme; text: "恢复推荐值"; onClicked: { bt.value = 4; files.value = 2; video.value = 1; rotation.checked = true; seconds.value = 120 } }
}
