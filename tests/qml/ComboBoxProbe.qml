import QtQuick
import QtQuick.Controls
import "../../src/mediadock/qml/components"
import "../../src/mediadock/qml/themes"

ApplicationWindow {
    id: root
    width: 280
    height: 120
    visible: true
    property bool dark: true
    property int selectedIndex: 1
    property int comboWidth: 220
    property var comboModel: ["普通", "当前", "其他"]
    property var popupObject: combo.popup
    property var popupContentObject: combo.popup.contentItem
    property var popupBackgroundObject: combo.popup.background
    property color popupBorderColor: combo.popup.background.border.color
    property var indicatorObject: combo.indicator
    property var contentObject: combo.contentItem

    Theme {
        id: theme
        dark: root.dark
    }

    ThemedComboBox {
        id: combo
        objectName: "probeCombo"
        theme: theme
        anchors.centerIn: parent
        width: root.comboWidth
        model: root.comboModel
        currentIndex: root.selectedIndex
    }
}
