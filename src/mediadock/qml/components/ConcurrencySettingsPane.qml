import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "concurrencySettingsPane"
    required property var theme
    required property var backend
    property var original: ({})
    property alias sharedLimit: shared.value
    readonly property bool consent: confirm.checked
    readonly property bool valid: mode.currentIndex === 0 || (bt.value + files.value + video.value <= 16 && (original.independent_confirmed || confirm.checked))
    function load() {
        original = backend.concurrencySettings
        mode.currentIndex = original.mode === "independent" ? 1 : 0
        shared.value = original.shared; bt.value = original.bt; files.value = original.file; video.value = original.video
        rotation.checked = original.rotation; seconds.value = original.rotation_seconds; confirm.checked = false
    }
    function policy() {
        return {schema: 1, mode: mode.currentIndex === 1 ? "independent" : "shared", bt: bt.value, file: files.value, video: video.value,
            rotation: rotation.checked, rotation_seconds: seconds.value, independent_confirmed: original.independent_confirmed || false}
    }
    spacing: 12
    Text { text: root.backend.concurrencyUsage; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    ThemedComboBox { id: mode; objectName: "concurrencyMode"; theme: root.theme; model: ["共享并发", "分类独立并发"]; Layout.fillWidth: true }
    GridLayout {
        columns: 2; Layout.fillWidth: true
        Text { text: "共享上限"; color: root.theme.text; visible: mode.currentIndex === 0 }
        SpinBox { id: shared; visible: mode.currentIndex === 0; from: 1; to: 8; editable: true }
        Text { text: "BT 并发"; color: root.theme.text; visible: mode.currentIndex === 1 }
        SpinBox { id: bt; objectName: "btConcurrency"; visible: mode.currentIndex === 1; from: 1; to: 8; editable: true }
        Text { text: "普通文件并发"; color: root.theme.text; visible: mode.currentIndex === 1 }
        SpinBox { id: files; objectName: "fileConcurrency"; visible: mode.currentIndex === 1; from: 1; to: 8; editable: true }
        Text { text: "视频并发"; color: root.theme.text; visible: mode.currentIndex === 1 }
        SpinBox { id: video; objectName: "videoConcurrency"; visible: mode.currentIndex === 1; from: 1; to: 8; editable: true }
    }
    Text { text: "总活动上限 " + (mode.currentIndex === 0 ? shared.value : bt.value + files.value + video.value) + "（分类合计最多 16；BT 校验并发 1）"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    CheckBox { id: rotation; objectName: "waitingPeersRotation"; text: "waiting_peers：无节点时轮换排队 BT"; enabled: mode.currentIndex === 1 }
    RowLayout {
        Text { text: "连续等待时间（秒）"; color: root.theme.text }
        SpinBox { id: seconds; objectName: "rotationSeconds"; from: 120; to: 3600; stepSize: 30; editable: true; enabled: rotation.checked && mode.currentIndex === 1 }
    }
    CheckBox { id: confirm; objectName: "queueConsent"; visible: mode.currentIndex === 1 && !root.original.independent_confirmed; text: "确认共享 " + (root.original.shared || 1) + " 改为 BT " + bt.value + " / 文件 " + files.value + " / 视频 " + video.value }
    Text { text: "任务并发不等于单文件连接数。下调上限会等待活动任务减少；停止未确认仍占名额。更改后点击保存设置。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    PrimaryButton { theme: root.theme; text: "恢复推荐值"; onClicked: { mode.currentIndex = 1; bt.value = 4; files.value = 2; video.value = 1; rotation.checked = true; seconds.value = 120 } }
}
