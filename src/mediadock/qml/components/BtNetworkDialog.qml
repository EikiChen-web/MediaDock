import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    required property var theme
    required property var controller
    title: "BT 网络设置"
    modal: true
    width: Math.min(700, parent.width - 36)
    height: Math.min(650, parent.height - 36)
    anchors.centerIn: parent
    readonly property string mode: ["loopback", "direct", "socks5"][network.currentIndex]
    background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: 12 }
    onOpened: {
        var p = controller.networkProfile
        network.currentIndex = Math.max(0, ["loopback", "direct", "socks5"].indexOf(p.mode))
        proxyHost.text = p.proxy_host
        proxyPort.value = p.proxy_port || 1080
        listen.value = p.listen_port
        dht.checked = p.dht; pex.checked = p.pex; udp.checked = p.udp_tracker
        consent.checked = false
    }
    contentItem: ColumnLayout {
        spacing: 10
        Text { text: "同一数据根只运行一个 BT 网络模式。切换会取消预览、暂停并保存全部 BT，再退出旧宿主；HTTP / 视频继续。旧任务须在详情中明确确认新 profile。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        ThemedComboBox {
            id: network; objectName: "btNetwork"; theme: root.theme; Layout.fillWidth: true
            enabled: !root.controller.busy
            model: ["本机演示（仅 loopback）", "公网直连", "SOCKS5（无认证，TCP-only）"]
            onCurrentIndexChanged: { if (root.controller && root.controller.ready) root.controller.cancelPreview() }
        }
        RowLayout {
            visible: root.mode === "socks5"
            TextField { id: proxyHost; objectName: "btProxyHost"; Layout.fillWidth: true; placeholderText: "SOCKS5 IPv4，例如 127.0.0.1" }
            SpinBox { id: proxyPort; objectName: "btProxyPort"; from: 1; to: 65535; editable: true }
        }
        RowLayout {
            visible: root.mode !== "socks5"
            Text { text: "IPv4 监听端口（0 自动）"; color: root.theme.text }
            SpinBox { id: listen; objectName: "btListenPort"; from: 0; to: 65535; editable: true }
        }
        RowLayout {
            visible: root.mode === "direct"
            CheckBox { id: dht; text: "DHT" }
            CheckBox { id: pex; text: "PEX" }
            CheckBox { id: udp; text: "UDP tracker" }
        }
        Text {
            Layout.fillWidth: true; wrapMode: Text.Wrap; color: root.theme.muted
            text: root.mode === "socks5"
                ? "TCP peer、HTTP/HTTPS tracker 经 SOCKS5；tracker 域名交由代理解析。认证、UDP、DHT、PEX、uTP、入站监听未开放。代理失败不会选择直连。仅 UDP tracker 的资源需要其他受支持来源。"
                : "TCP peer 和 HTTP/HTTPS tracker；直连可启用 DHT、PEX、UDP tracker。IPv6、uTP、LSD、UPnP、NAT-PMP 与 web seed 未开放。监听成功不代表公网入站可达。"
        }
        Text { text: "BT 不继承 HTTP 代理。不修改系统网络，也不提供匿名性保证。private torrent 仅使用原授权 tracker；private 磁力可能需要原始 .torrent。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: "下载与上传限速按任务设置：创建 BT 任务时填写，任务详情中可查看。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { text: "当前：" + root.controller.networkProfile.mode + " · 实际监听：" + (root.controller.networkStatus.bound_port || "未绑定") + " · 错误码：" + (root.controller.networkStatus.listen_error || 0); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
        CheckBox { id: consent; objectName: "btPublicConsent"; visible: root.mode !== "loopback"; text: "我确认启用公网 BT，理解下载期间也可能上传" }
        Item { Layout.fillHeight: true }
        RowLayout {
            PrimaryButton {
                objectName: "btApplyNetwork"; theme: root.theme; text: "确认并应用"
                enabled: !root.controller.busy && (root.mode === "loopback" || consent.checked)
                onClicked: {
                    if (root.controller.applyNetwork(root.mode,
                        root.mode === "socks5" ? proxyHost.text : "",
                        root.mode === "socks5" ? proxyPort.value : 0,
                        root.mode === "socks5" ? 0 : listen.value,
                        root.mode === "direct" && dht.checked,
                        root.mode === "direct" && pex.checked,
                        root.mode === "direct" && udp.checked, consent.checked)) root.close()
                }
            }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "取消"; onClicked: root.close() }
        }
    }
}
