import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    objectName: "taskDetailsDialog"
    required property var backend
    required property var theme
    readonly property var detail: backend.taskDetails
    width: Math.min(parent ? parent.width - 32 : 860, 860)
    height: Math.min(parent ? parent.height - 32 : 740, 740)
    modal: true
    padding: 18
    visible: !!detail.task_id
    closePolicy: Popup.CloseOnEscape
    onClosed: { if (detail.task_id) backend.closeTaskDetails() }
    background: Rectangle { color: root.theme.surface; radius: root.theme.radiusLarge; border.color: root.theme.border; border.width: 1 }
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Text { text: "任务详情"; color: root.theme.text; font.pixelSize: 18; font.bold: true; Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; compact: true; text: "复制诊断信息"; onClicked: root.backend.copyTaskDiagnostics() }
            PrimaryButton { theme: root.theme; compact: true; text: "关闭"; onClicked: root.close() }
        }
        ScrollView {
            id: scroller
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ColumnLayout {
                width: scroller.availableWidth
                spacing: 14
                Repeater {
                    model: root.detail.is_file ? [
                        { heading: "普通文件", rows: root.detail.basic || [] },
                        { heading: "传输信息", rows: root.detail.requested || [] }
                    ] : [
                        { heading: "基本信息 · 任务快照", rows: root.detail.basic || [] },
                        { heading: "A. 请求设置 · 用户意图", rows: root.detail.requested || [] },
                        { heading: "B. 本次 yt-dlp 选择结果", rows: root.detail.selected || [] },
                        { heading: "C. 本地文件实测 · 当前 ffprobe 查询", rows: root.detail.measured || [] }
                    ]
                    delegate: ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 6
                        Text { text: modelData.heading; color: root.theme.accent; font.pixelSize: 14; font.bold: true; textFormat: Text.PlainText }
                        Repeater {
                            model: modelData.rows
                            delegate: ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                spacing: 2
                                Text { text: modelData.label; color: root.theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.value)
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WrapAnywhere
                                    color: root.theme.text
                                    font.pixelSize: 12
                                }
                            }
                        }
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: root.detail.probe_status || ""
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                    color: root.theme.muted
                    font.pixelSize: 12
                }
            }
        }
        Text { Layout.fillWidth: true; text: "复制时隐藏个人路径与敏感信息；诊断信息不会自动上传。"; color: root.theme.subtle; font.pixelSize: 11; wrapMode: Text.Wrap }
    }
}
