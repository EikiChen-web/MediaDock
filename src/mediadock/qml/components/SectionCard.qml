import QtQuick

Rectangle {
    property var theme: null
    radius: theme ? theme.radiusLarge : 18
    color: theme ? theme.card : "#131C2B"
    border.width: 1
    border.color: theme ? theme.border : "#26344B"
}
