import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "btSettingsPane"
    required property var theme
    required property var controller
    readonly property string mode: ["loopback", "direct", "socks5"][network.currentIndex]
    function load() {
        var p = controller.networkProfile
        network.currentIndex = Math.max(0, ["loopback", "direct", "socks5"].indexOf(p.mode))
        proxyHost.text = p.proxy_host; proxyPort.value = p.proxy_port || 1080; listen.value = p.listen_port
        dht.checked = p.dht; pex.checked = p.pex; udp.checked = p.udp_tracker; consent.checked = false
    }
    spacing: 12
    Text { text: "全局默认 BT profile"; color: root.theme.text; font.pixelSize: 17 }
    Text { text: "当前生效：" + root.controller.networkProfile.mode; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text { text: "应用网络更改会保存并暂停 BT，再切换网络。HTTP / 视频可继续。旧任务须在任务设置 → BT 中明确确认新 profile。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    ThemedComboBox { id: network; objectName: "btNetwork"; theme: root.theme; Layout.fillWidth: true; enabled: !root.controller.busy; model: ["Loopback（仅本机）", "Direct（公网直连）", "SOCKS5（无认证，TCP-only）"] }
    RowLayout {
        visible: root.mode === "socks5"
        TextField { id: proxyHost; objectName: "btProxyHost"; Layout.fillWidth: true; placeholderText: "SOCKS5 IPv4，例如 127.0.0.1" }
        SpinBox { id: proxyPort; objectName: "btProxyPort"; from: 1; to: 65535; editable: true }
    }
    RowLayout {
        visible: root.mode !== "socks5"
        Text { text: "监听端口（0 自动）"; color: root.theme.text }
        SpinBox { id: listen; objectName: "btListenPort"; from: 0; to: 65535; editable: true }
    }
    RowLayout {
        visible: root.mode === "direct"
        CheckBox { id: dht; text: "DHT" }
        CheckBox { id: pex; text: "PEX" }
        CheckBox { id: udp; text: "UDP tracker" }
    }
    Text { Layout.fillWidth: true; wrapMode: Text.Wrap; color: root.theme.muted; text: root.mode === "socks5"
        ? "TCP peer 与 HTTP/HTTPS tracker 经 SOCKS5；域名由代理解析。认证、UDP、DHT、PEX、uTP、入站监听未开放。代理失败不会改为直连。"
        : "TCP peer 与 HTTP/HTTPS tracker；Direct 可启用 DHT、PEX、UDP tracker。IPv6、uTP、LSD、UPnP、NAT-PMP、web seed 未开放。监听成功不代表公网入站可达。" }
    Text { text: "BT 不继承 HTTP 代理。未知 Magnet 不自动使用公共来源；补充 Tracker 需要本任务公开声明及披露确认。Private torrent 仅使用授权 Tracker。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    CheckBox { id: consent; objectName: "btPublicConsent"; visible: root.mode !== "loopback"; text: "确认启用公网 BT，理解下载期间也可能上传" }
    PrimaryButton {
        objectName: "btApplyNetwork"; theme: root.theme; text: "应用全局 BT 设置"
        enabled: !root.controller.busy && (root.mode === "loopback" || consent.checked)
        onClicked: if (root.controller.applyNetwork(root.mode, root.mode === "socks5" ? proxyHost.text : "", root.mode === "socks5" ? proxyPort.value : 0,
            root.mode === "socks5" ? 0 : listen.value, root.mode === "direct" && dht.checked, root.mode === "direct" && pex.checked,
            root.mode === "direct" && udp.checked, consent.checked)) consent.checked = false
    }
    Text { text: root.controller.message; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
}
