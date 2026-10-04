import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    objectName: "playlistInspector"
    required property var backend
    required property var theme
    property string qualityLabel: ""
    property string containerLabel: ""
    property string directory: ""
    property bool forceDirect: false
    property string genericRoute: "auto"
    property string customFormat: ""
    width: Math.min(parent ? parent.width - 34 : 1080, 1120)
    height: Math.min(parent ? parent.height - 34 : 720, 720)
    modal: true
    visible: backend.playlistInspectorOpen
    padding: 0
    closePolicy: Popup.CloseOnEscape

    onClosed: {
        if (backend.playlistInspectorOpen)
            backend.closePlaylistInspector()
    }

    background: Rectangle {
        color: root.theme.surface
        radius: root.theme.radiusLarge
        border.width: 1
        border.color: root.theme.border
    }

    contentItem: ColumnLayout {
        spacing: 0

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 62
            Layout.leftMargin: 20
            Layout.rightMargin: 14
            spacing: 12

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    Layout.fillWidth: true
                    text: root.backend.playlistAnalysisResult.title || "Playlist Inspector"
                    textFormat: Text.PlainText
                    color: root.theme.text
                    font.pixelSize: 17
                    font.weight: Font.DemiBold
                    elide: Text.ElideRight
                }
                Text {
                    Layout.fillWidth: true
                    text: root.backend.playlistAnalysisResult.uploader || "YouTube 播放列表"
                    textFormat: Text.PlainText
                    color: root.theme.muted
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }
            }
            Text {
                text: "已选择 " + root.backend.playlistSelectedCount + " · 隐藏已选 " + root.backend.playlistEntryModel.hiddenSelectedCount
                color: root.theme.accent
                font.pixelSize: 13
                font.weight: Font.DemiBold
            }
            PrimaryButton {
                theme: root.theme
                compact: true
                text: "关闭"
                onClicked: root.close()
            }
        }

        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: root.theme.border }

        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            Layout.topMargin: 10
            Text {
                Layout.fillWidth: true
                text: root.backend.playlistRecordSummary + " · 已记录 " + root.backend.playlistEntryModel.recordedCount
                    + " / 当前解析到 " + root.backend.playlistEntryModel.totalCount
                    + (root.backend.playlistAnalysisResult.is_mix ? "（本次解析快照）" : "")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: root.theme.muted
                font.pixelSize: 12
            }
            PrimaryButton {
                theme: root.theme; compact: true; text: "刷新下载记录"
                enabled: !root.backend.playlistAnalysisBusy && !root.backend.playlistRecordsBusy
                onClicked: root.backend.refreshPlaylistRecords()
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            Layout.topMargin: 12
            Layout.bottomMargin: 8
            visible: !!root.backend.playlistAnalysisResult.warning
            implicitHeight: warningText.implicitHeight + 16
            radius: root.theme.radiusSmall
            color: Qt.rgba(root.theme.warning.r, root.theme.warning.g, root.theme.warning.b, root.theme.dark ? 0.10 : 0.14)
            Text {
                id: warningText
                anchors.fill: parent
                anchors.margins: 8
                text: root.backend.playlistAnalysisResult.warning || ""
                color: root.theme.warning
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            spacing: 8

            TextField {
                id: searchField
                Layout.fillWidth: true
                implicitHeight: 36
                placeholderText: "搜索标题、作者或视频 ID"
                color: root.theme.text
                placeholderTextColor: root.theme.subtle
                selectByMouse: true
                onTextChanged: root.backend.playlistEntryModel.setSearchText(text)
                background: Rectangle {
                    radius: root.theme.radiusSmall
                    color: root.theme.surfaceAlt
                    border.width: parent.activeFocus ? 2 : 1
                    border.color: parent.activeFocus ? root.theme.accent : root.theme.border
                }
            }
            PrimaryButton { theme: root.theme; compact: true; text: "全选"; onClicked: root.backend.selectPlaylistAll() }
            PrimaryButton { theme: root.theme; compact: true; text: "全不选"; onClicked: root.backend.clearPlaylistSelection() }
            PrimaryButton { theme: root.theme; compact: true; text: "反选"; onClicked: root.backend.invertPlaylistSelection() }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            Layout.topMargin: 8
            PrimaryButton {
                objectName: "selectUndownloadedButton"
                theme: root.theme; compact: true
                text: root.backend.playlistEntryModel.searchText ? "仅选择当前结果中未下载" : "仅选择未下载"
                enabled: !root.backend.playlistAnalysisBusy && !root.backend.playlistRecordsBusy
                onClicked: root.backend.selectPlaylistUndownloaded()
            }
            Text {
                Layout.fillWidth: true
                text: "已有记录但文件缺失的条目不会自动重下，可通过现有重新下载操作处理。\n"
                    + "无法判断 " + root.backend.playlistEntryModel.unknownCount + " 条；可手动选择，最终由现有下载链判重。"
                textFormat: Text.PlainText
                color: root.theme.subtle
                wrapMode: Text.Wrap
                font.pixelSize: 11
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            Layout.topMargin: 8
            Layout.bottomMargin: 10
            spacing: 8
            Text { text: "选择范围"; color: root.theme.muted; font.pixelSize: 12 }
            TextField {
                id: rangeField
                Layout.preferredWidth: 130
                implicitHeight: 34
                placeholderText: "1 - 20"
                color: root.theme.text
                placeholderTextColor: root.theme.subtle
                selectByMouse: true
                background: Rectangle { radius: root.theme.radiusSmall; color: root.theme.surfaceAlt; border.width: 1; border.color: parent.activeFocus ? root.theme.accent : root.theme.border }
            }
            PrimaryButton {
                theme: root.theme
                compact: true
                text: "选择范围"
                onClicked: root.backend.selectPlaylistRangeText(rangeField.text)
            }
            Item { Layout.fillWidth: true }
            Text {
                text: root.backend.playlistAnalysisBusy ? "正在读取条目…" : ("当前结果 " + root.backend.playlistEntryModel.visibleCount + " / " + root.backend.playlistEntryModel.totalCount)
                color: root.theme.muted
                font.pixelSize: 12
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            Layout.preferredHeight: 32
            color: root.theme.surfaceAlt
            radius: root.theme.radiusSmall
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 12
                anchors.rightMargin: 12
                Text { text: "选择"; color: root.theme.subtle; font.pixelSize: 11; Layout.preferredWidth: 48 }
                Text { text: "序号"; color: root.theme.subtle; font.pixelSize: 11; Layout.preferredWidth: 46 }
                Text { text: "标题"; color: root.theme.subtle; font.pixelSize: 11; Layout.fillWidth: true }
                Text { text: "时长"; color: root.theme.subtle; font.pixelSize: 11; Layout.preferredWidth: 72; horizontalAlignment: Text.AlignRight }
                Text { text: "下载记录"; color: root.theme.subtle; font.pixelSize: 11; Layout.preferredWidth: 190 }
            }
        }

        ListView {
            id: entriesView
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            clip: true
            spacing: 2
            model: root.backend.playlistEntryModel
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { }

            delegate: Rectangle {
                id: entryDelegate
                required property string rowKey
                required property bool selected
                required property bool selectable
                required property int playlistIndex
                required property string title
                required property string durationText
                required property string availability
                required property string recordLabel
                width: entriesView.width - (entriesView.ScrollBar.vertical.visible ? 12 : 0)
                height: 40
                radius: root.theme.radiusSmall
                color: entryDelegate.selected ? Qt.rgba(root.theme.accent.r, root.theme.accent.g, root.theme.accent.b, root.theme.dark ? 0.16 : 0.10) : (hoverHandler.hovered ? root.theme.cardHover : "transparent")

                HoverHandler { id: hoverHandler }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 6
                    anchors.rightMargin: 10
                    spacing: 6
                    CheckBox {
                        Layout.preferredWidth: 42
                        checked: entryDelegate.selected
                        enabled: entryDelegate.selectable
                        onToggled: root.backend.setPlaylistEntrySelected(entryDelegate.rowKey, checked)
                    }
                    Text {
                        Layout.preferredWidth: 46
                        text: String(entryDelegate.playlistIndex).padStart(3, "0")
                        color: entryDelegate.selectable ? root.theme.muted : root.theme.subtle
                        font.pixelSize: 12
                    }
                    Text {
                        Layout.fillWidth: true
                        text: entryDelegate.title + (entryDelegate.availability ? "  ·  " + entryDelegate.availability : "")
                        textFormat: Text.PlainText
                        color: entryDelegate.selectable ? root.theme.text : root.theme.subtle
                        font.pixelSize: 12
                        elide: Text.ElideRight
                    }
                    Text {
                        Layout.preferredWidth: 72
                        text: entryDelegate.durationText
                        color: root.theme.muted
                        font.pixelSize: 12
                        horizontalAlignment: Text.AlignRight
                    }
                    Text {
                        Layout.preferredWidth: 190
                        text: entryDelegate.recordLabel
                        textFormat: Text.PlainText
                        color: root.theme.muted
                        font.pixelSize: 11
                        elide: Text.ElideRight
                        ToolTip.visible: recordHover.hovered
                        ToolTip.text: text
                        HoverHandler { id: recordHover }
                    }
                }
            }
        }

        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: root.theme.border }

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 58
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            spacing: 10
            Text {
                Layout.fillWidth: true
                text: "选择后，每个视频会创建一个独立的普通下载任务。"
                color: root.theme.subtle
                font.pixelSize: 11
                elide: Text.ElideRight
            }
            PrimaryButton {
                theme: root.theme
                text: "加入下载队列"
                primary: true
                enabled: !root.backend.playlistAnalysisBusy && root.backend.playlistSelectedCount > 0
                onClicked: root.backend.enqueuePlaylistSelection(
                    false,
                    root.qualityLabel,
                    root.containerLabel,
                    root.directory,
                    root.forceDirect,
                    root.genericRoute,
                    root.customFormat
                )
            }
        }
    }
}
