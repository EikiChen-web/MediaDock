import QtQuick
import QtQuick.Controls

ComboBox {
    id: control

    required property var theme

    implicitHeight: 40
    hoverEnabled: true
    padding: 0

    // Keep the indicator in the shared component so open/closed and disabled
    // states use the same theme token instead of a style-default gray.
    palette.button: control.theme.comboBackground
    palette.buttonText: control.theme.comboIndicator
    palette.text: control.theme.comboText
    palette.highlight: control.theme.comboSelectedBackground
    palette.highlightedText: control.theme.comboSelectedText

    indicator: Canvas {
        id: comboIndicator
        objectName: "comboIndicator"
        property color indicatorColor: !control.enabled
            ? control.theme.comboDisabledText
            : control.theme.comboIndicator
        x: control.width - width
        y: 0
        width: 32
        height: control.height
        opacity: control.enabled ? 1 : 0.55

        onPaint: {
            var context = getContext("2d")
            context.clearRect(0, 0, width, height)
            context.strokeStyle = indicatorColor
            context.lineWidth = 2
            context.lineCap = "round"
            context.beginPath()
            if (control.popup.visible) {
                context.moveTo(width * 0.32, height * 0.56)
                context.lineTo(width * 0.50, height * 0.40)
                context.lineTo(width * 0.68, height * 0.56)
            } else {
                context.moveTo(width * 0.32, height * 0.44)
                context.lineTo(width * 0.50, height * 0.60)
                context.lineTo(width * 0.68, height * 0.44)
            }
            context.stroke()
        }

        Connections {
            target: control.popup
            function onVisibleChanged() { comboIndicator.requestPaint() }
        }
        onIndicatorColorChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
    }

    contentItem: Text {
        id: selectedText
        objectName: "comboSelectedText"
        leftPadding: 12
        // ComboBox already sizes contentItem to availableWidth, which excludes
        // the indicator slot. Only the text-to-edge inset belongs here; adding
        // indicator.width again would reserve the same space twice.
        rightPadding: 12
        text: control.displayText
        color: !control.enabled ? control.theme.comboDisabledText : control.theme.comboText
        font.pixelSize: 13
        font.weight: Font.Medium
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    background: Rectangle {
        objectName: "comboBackground"
        radius: control.theme.radiusSmall
        color: !control.enabled ? control.theme.comboDisabledBackground : control.theme.comboBackground
        border.width: control.activeFocus || control.popup.visible ? 2 : 1
        border.color: !control.enabled
            ? control.theme.border
            : control.activeFocus || control.popup.visible
                ? control.theme.accent
                : control.theme.border
    }

    delegate: ItemDelegate {
        id: itemDelegate
        objectName: "comboDelegate"
        required property int index
        required property var modelData
        property bool currentItem: control.currentIndex === index
        property bool highlightedItem: control.highlightedIndex === index
        width: control.popup.width - control.popup.leftPadding - control.popup.rightPadding
        implicitHeight: 36
        padding: 0
        hoverEnabled: true
        enabled: control.enabled

        contentItem: Text {
            objectName: "comboItemText"
            leftPadding: 12
            rightPadding: 12
            text: itemDelegate.modelData
            color: !itemDelegate.enabled
                ? control.theme.comboDisabledText
                : itemDelegate.currentItem && itemDelegate.hovered
                    ? control.theme.comboCurrentHoveredText
                    : itemDelegate.currentItem
                        ? control.theme.comboSelectedText
                        : itemDelegate.hovered || itemDelegate.highlightedItem
                            ? control.theme.comboHoverText
                            : control.theme.comboItemText
            font.pixelSize: 13
            font.weight: itemDelegate.currentItem ? Font.DemiBold : Font.Normal
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }

        background: Rectangle {
            objectName: "comboItemBackground"
            radius: control.theme.radiusSmall
            color: !itemDelegate.enabled
                ? control.theme.comboDisabledBackground
                : itemDelegate.currentItem && itemDelegate.hovered
                    ? control.theme.comboCurrentHoveredBackground
                    : itemDelegate.currentItem
                        ? control.theme.comboSelectedBackground
                        : itemDelegate.hovered || itemDelegate.highlightedItem
                            ? control.theme.comboHoverBackground
                            : control.theme.comboPopupBackground
            border.width: itemDelegate.currentItem || itemDelegate.highlightedItem ? 1 : 0
            border.color: itemDelegate.currentItem && itemDelegate.hovered
                ? control.theme.comboCurrentHoveredText
                : itemDelegate.currentItem
                    ? control.theme.comboSelectedText
                    : control.theme.comboPopupBorder
        }
    }

    popup: Popup {
        id: comboPopup
        objectName: "comboPopup"
        y: control.height
        width: Math.max(control.width, 160)
        padding: 4
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        contentItem: ListView {
            id: popupList
            objectName: "comboPopupList"
            clip: true
            implicitHeight: Math.min(contentHeight, 320 - comboPopup.topPadding - comboPopup.bottomPadding)
            model: control.delegateModel
            currentIndex: control.highlightedIndex
            boundsBehavior: Flickable.StopAtBounds
            ScrollIndicator.vertical: ScrollIndicator {
                id: popupScrollIndicator
                objectName: "comboScrollIndicator"
                contentItem: Rectangle {
                    implicitWidth: 4
                    radius: width / 2
                    color: control.theme.comboPopupBorder
                    opacity: popupScrollIndicator.active ? 0.9 : 0.35
                }
            }
        }

        background: Rectangle {
            objectName: "comboPopupBackground"
            radius: control.theme.radiusSmall
            color: control.theme.comboPopupBackground
            border.width: 1
            border.color: control.theme.comboPopupBorder
        }
    }
}
