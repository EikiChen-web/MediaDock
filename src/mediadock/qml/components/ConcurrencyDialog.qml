import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    required property var theme
    required property var backend
    property var original: ({})
    modal: true; title: "下载 / 队列并发设置"
    width: Math.min(560, parent.width - 36); height: Math.min(600, parent.height - 36)
    anchors.centerIn: parent
    onOpened: {
        original = backend.concurrencySettings
        mode.currentIndex = original.mode === "independent" ? 1 : 0
        shared.value = original.shared; bt.value = original.bt; files.value = original.file; video.value = original.video
        rotation.checked = original.rotation; seconds.value = original.rotation_seconds; confirm.checked = false
    }
    background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: 12 }
    contentItem: ColumnLayout {
        Text { text: root.backend.concurrencyUsage; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        ThemedComboBox { id: mode; objectName: "concurrencyMode"; theme: root.theme; model: ["原共享并发", "分类独立并发"]; Layout.fillWidth: true }
        GridLayout {
            columns: 2; Layout.fillWidth: true
            Text { text: "共享上限"; color: root.theme.text; visible: mode.currentIndex === 0 }
            SpinBox { id: shared; visible: mode.currentIndex === 0; from: 1; to: 8; editable: true }
            Text { text: "BT 活动上限"; color: root.theme.text; visible: mode.currentIndex === 1 }
            SpinBox { id: bt; objectName: "btConcurrency"; visible: mode.currentIndex === 1; from: 1; to: 8; editable: true }
            Text { text: "普通文件上限"; color: root.theme.text; visible: mode.currentIndex === 1 }
            SpinBox { id: files; visible: mode.currentIndex === 1; from: 1; to: 8; editable: true }
            Text { text: "视频上限"; color: root.theme.text; visible: mode.currentIndex === 1 }
            SpinBox { id: video; visible: mode.currentIndex === 1; from: 1; to: 8; editable: true }
        }
        Text { text: "总活动上限 " + (mode.currentIndex === 0 ? shared.value : bt.value + files.value + video.value) + "（分类合计最多 16；BT 校验并发 1）"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        CheckBox { id: rotation; text: "无节点时轮换其他排队 BT"; enabled: mode.currentIndex === 1 }
        RowLayout {
            Text { text: "连续无 payload / 无节点（秒）"; color: root.theme.text }
            SpinBox { id: seconds; from: 120; to: 3600; stepSize: 30; editable: true; enabled: rotation.checked && mode.currentIndex === 1 }
        }
        CheckBox { id: confirm; visible: mode.currentIndex === 1 && !root.original.independent_confirmed; text: "确认从共享 " + (root.original.shared || 1) + " 改为 BT " + bt.value + " / 普通 " + files.value + " / 视频 " + video.value; Layout.fillWidth: true }
        Text { text: "任务并发不等于单文件连接数；提高并发不保证提高总速度。下调不会强杀活动任务；停止未确认仍占名额。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: root.backend.statusMessage; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Item { Layout.fillHeight: true }
        RowLayout {
            PrimaryButton { theme: root.theme; text: "恢复推荐值"; onClicked: { mode.currentIndex = 1; bt.value = 4; files.value = 2; video.value = 1; rotation.checked = true; seconds.value = 120 } }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "保存"; enabled: bt.value + files.value + video.value <= 16 && (mode.currentIndex !== 1 || root.original.independent_confirmed || confirm.checked); onClicked: {
                if (root.backend.saveConcurrency({schema: 1, mode: mode.currentIndex === 1 ? "independent" : "shared", bt: bt.value, file: files.value, video: video.value,
                    rotation: rotation.checked, rotation_seconds: seconds.value, independent_confirmed: root.original.independent_confirmed, shared: shared.value}, confirm.checked)) root.close()
            } }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
