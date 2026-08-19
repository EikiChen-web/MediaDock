import QtQuick

QtObject {
    property bool dark: true

    readonly property color background: dark ? "#0B0F18" : "#F3F6FB"
    readonly property color surface: dark ? "#111827" : "#FFFFFF"
    readonly property color surfaceAlt: dark ? "#182235" : "#EEF2F8"
    readonly property color card: dark ? "#131C2B" : "#FFFFFF"
    readonly property color cardHover: dark ? "#19263A" : "#F7F9FC"
    readonly property color border: dark ? "#26344B" : "#DCE3ED"
    readonly property color text: dark ? "#F4F7FC" : "#172033"
    readonly property color muted: dark ? "#91A0B8" : "#66738A"
    readonly property color subtle: dark ? "#61708A" : "#8A96A9"
    readonly property color accent: "#6C7CFF"
    readonly property color accentHover: "#8290FF"
    readonly property color accentSoft: dark ? "#222B55" : "#E8EBFF"
    readonly property color success: "#38D39F"
    readonly property color warning: "#F5B94C"
    readonly property color danger: "#FF6B7A"
    readonly property color info: "#58B7FF"
    readonly property color overlay: dark ? "#B8000000" : "#66000000"

    // ComboBox colors are paired deliberately: every foreground has a matching
    // background for light/dark, hover, selected, and disabled states.
    readonly property color comboBackground: dark ? "#162033" : "#FFFFFF"
    readonly property color comboText: dark ? "#F4F7FC" : "#172033"
    readonly property color comboPopupBackground: dark ? "#111827" : "#FFFFFF"
    readonly property color comboPopupBorder: dark ? "#42516D" : "#C3CDDD"
    readonly property color comboItemText: dark ? "#F4F7FC" : "#172033"
    readonly property color comboHoverBackground: dark ? "#263552" : "#E8EEF8"
    readonly property color comboHoverText: dark ? "#F4F7FC" : "#172033"
    readonly property color comboSelectedBackground: dark ? "#4253C0" : "#4052C4"
    readonly property color comboSelectedText: "#FFFFFF"
    readonly property color comboCurrentHoveredBackground: dark ? "#5264DE" : "#3448B8"
    readonly property color comboCurrentHoveredText: "#FFFFFF"
    readonly property color comboDisabledBackground: dark ? "#161D2A" : "#E7EBF2"
    readonly property color comboDisabledText: dark ? "#73819A" : "#7A879A"
    readonly property color comboIndicator: dark ? "#C8D2E5" : "#44516A"

    readonly property int radiusSmall: 8
    readonly property int radius: 13
    readonly property int radiusLarge: 18
    readonly property int spacing: 12
}
