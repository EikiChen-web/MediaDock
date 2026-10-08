import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    required property var theme
    required property var backend
    required property string kind
    property alias directory: directoryField.text
    readonly property int downloadLimit: down.value * 1024
    readonly property int uploadLimit: up.value * 1024
    function load(directory, download, upload) { directoryField.text = directory; down.value = download / 1024; up.value = (upload || 0) / 1024 }
    spacing: 10
    RowLayout {
        Layout.fillWidth: true
        LabeledField { id: directoryField; objectName: "settings" + root.kind + "Directory"; theme: root.theme; label: ({video: "视频", file: "普通文件", bt: "BT"})[root.kind] + "默认下载目录"; Layout.fillWidth: true }
        PrimaryButton { objectName: "settings" + root.kind + "BrowseDirectory"; theme: root.theme; text: "浏览"; Layout.alignment: Qt.AlignBottom; onClicked: { var chosen = root.backend.chooseDownloadDirectory(directoryField.text); if (chosen) directoryField.text = chosen } }
    }
    Text { text: root.kind === "video" ? "视频任务默认下载限速（每任务）" : root.kind === "bt" ? "BT 会话整体下载 / 上传限速（含本地节点）" : "普通下载整体限速（共享 aria2 宿主）"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    RowLayout {
        Text { text: "下载 KiB/s"; color: root.theme.muted }
        SpinBox { id: down; objectName: "settings" + root.kind + "DownloadLimit"; from: 0; to: 1048576; editable: true }
        Text { visible: root.kind === "bt"; text: "上传 KiB/s"; color: root.theme.muted }
        SpinBox { id: up; objectName: "settings" + root.kind + "UploadLimit"; visible: root.kind === "bt"; from: 0; to: 1048576; editable: true }
    }
    Text { text: root.kind === "video" ? "0 不限速。保存后下次启动 / 恢复生效；不重启正在下载的进程。" : "0 不限速。保存后由引擎确认即时应用；引擎未运行时下次启动生效。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text {
        objectName: "settings" + root.kind + "RateStatus"
        Accessible.id: objectName
        Accessible.role: Accessible.StaticText
        Accessible.name: text
        visible: root.kind !== "video"
        text: "引擎状态：" + ({pending: "等待下次启动或确认", applied: "已确认生效", failed: "应用失败，请重试保存并查看诊断"})[((root.backend.settings || {})[root.kind === "bt" ? "btRateStatus" : "fileRateStatus"] || {}).state || "pending"]
        color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true
    }
}
