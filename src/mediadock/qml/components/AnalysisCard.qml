import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SectionCard {
    id: root
    required property var result
    property bool busy: false

    implicitHeight: content.implicitHeight + 28

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            id: content
            width: parent.width - 28
            x: 14
            y: 14
            spacing: 12

        RowLayout {
            Layout.fillWidth: true
            Text { text: "分析结果"; color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold }
            Item { Layout.fillWidth: true }
            BusyIndicator { running: root.busy; visible: running; implicitWidth: 30; implicitHeight: 30 }
            StatusPill {
                visible: !!(!root.busy && root.result && root.result.title)
                theme: root.theme
                text: root.result.siteName || "通用站点"
                statusColor: root.result.site === "youtube" ? theme.danger : root.result.site === "bilibili" ? theme.info : theme.accent
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 180
            radius: theme.radius
            color: theme.surfaceAlt
            clip: true
            Image {
                id: preview
                anchors.fill: parent
                source: root.result ? (root.result.thumbnail || "") : ""
                asynchronous: true
                cache: true
                fillMode: Image.PreserveAspectCrop
            }
            Rectangle {
                anchors.fill: parent
                visible: preview.status !== Image.Ready
                color: theme.surfaceAlt
                Text {
                    anchors.centerIn: parent
                    text: root.busy ? "正在读取媒体信息…" : "粘贴链接后点击分析"
                    color: theme.subtle
                    font.pixelSize: 13
                }
            }
        }

        Text {
            Layout.fillWidth: true
            text: root.result && root.result.title ? root.result.title : "尚未分析"
            color: theme.text
            font.pixelSize: 17
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
        }

        Text {
            Layout.fillWidth: true
            text: root.result && root.result.uploader ? root.result.uploader : "作者 / 频道将在这里显示"
            color: theme.muted
            font.pixelSize: 13
            elide: Text.ElideRight
        }

            GridLayout {
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 10
            rowSpacing: 10

            Repeater {
                model: [
                    {label: "类型", value: root.result && root.result.mediaType ? root.result.mediaType : "—"},
                    {label: "时长", value: root.result && root.result.durationText ? root.result.durationText : "—"},
                    {label: "预计条目数量", value: root.result && root.result.estimatedCount ? String(root.result.estimatedCount) : "—"},
                    {label: "下载范围", value: root.result && root.result.downloadScopeLabel ? root.result.downloadScopeLabel : "待选择"},
                    {label: "最高分辨率", value: root.result && root.result.maxResolution ? root.result.maxResolution : "待分析"},
                    {label: "登录状态", value: root.result && root.result.loginRequired ? "可能需要登录" : "未检测到要求"},
                    {label: "提取器", value: root.result && root.result.extractor ? root.result.extractor : "—"}
                ]
                delegate: Rectangle {
                    required property var modelData
                    Layout.fillWidth: true
                    implicitHeight: 54
                    radius: theme.radiusSmall
                    color: theme.surface
                    Column {
                        anchors.fill: parent
                        anchors.margins: 9
                        spacing: 3
                        Text { text: modelData.label; color: theme.subtle; font.pixelSize: 10 }
                        Text { width: parent.width; text: modelData.value; color: theme.text; font.pixelSize: 12; font.weight: Font.Medium; elide: Text.ElideRight }
                    }
                }
            }
            }
        }
    }
}
