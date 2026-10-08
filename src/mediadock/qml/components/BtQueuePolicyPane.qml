import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    required property var theme
    required property var backend
    function load() { var p = backend.concurrencySettings; rotation.checked = p.rotation; seconds.value = p.rotation_seconds }
    function policy() { return {rotation: rotation.checked, rotation_seconds: seconds.value} }
    Text { text: "无节点任务轮换"; color: root.theme.text; font.pixelSize: 16 }
    CheckBox { id: rotation; objectName: "waitingPeersRotation"; text: "无可用节点时轮换排队 BT 任务" }
    RowLayout {
        Text { text: "连续等待时间（秒）"; color: root.theme.muted }
        SpinBox { id: seconds; objectName: "rotationSeconds"; from: 120; to: 3600; stepSize: 30; editable: true; enabled: rotation.checked }
    }
    Text { text: "BT 文件校验同时最多 1 个任务；等待节点的任务保留恢复数据，轮换不改变三个队列的独立额度。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    PrimaryButton { objectName: "btQueuePolicyLast"; theme: root.theme; text: "恢复推荐轮换策略"; onClicked: { rotation.checked = true; seconds.value = 120 } }
}
