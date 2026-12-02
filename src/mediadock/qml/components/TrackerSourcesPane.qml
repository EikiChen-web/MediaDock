import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "trackerSourcesPane"
    required property var theme
    required property var backend
    readonly property var controller: backend.btImports
    property string previewUrl: ""
    readonly property var manualStats: { var profile = backend.btController.networkProfile; return controller.manualCounts(manual.text) }
    readonly property var cache: { var sources = controller.sources; return controller.globalSourceStatus(source.text) }
    readonly property var previewData: previewUrl === source.text && controller.sourcePreview.source_url === source.text ? controller.sourcePreview : ({})
    property string cleanNotice: ""
    function fetchList() {
        previewUrl = source.text
        controller.fetchGlobalSource(source.text, route.currentIndex === 1 ? "http_proxy" : "bt")
    }
    function load() {
        var saved = controller.globalSettings
        manualEnabled.checked = saved.manual_enabled === true
        urlEnabled.checked = saved.url_enabled === true
        manual.text = saved.manual_text || ""
        source.text = saved.source_url || ""
        route.currentIndex = saved.fetch_route === "http_proxy" ? 1 : 0
        cleanNotice = ""
        previewUrl = ""
    }
    function draft() {
        return {manual_enabled: manualEnabled.checked, manual_text: manual.text,
                url_enabled: urlEnabled.checked, source_url: source.text,
                fetch_route: route.currentIndex === 1 ? "http_proxy" : "bt"}
    }
    spacing: 12
    Text { text: "全局 Tracker"; color: root.theme.text; font.pixelSize: 17 }
    Text { text: "只在创建新公开 BT 任务时取快照。Private 不附加；未知 Magnet 先使用原始来源获取元数据。已有任务通过任务设置修改。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    CheckBox { id: manualEnabled; objectName: "globalManualTrackersEnabled"; text: "自动附加以下 Tracker 到新建的公开 BT 任务"; Layout.fillWidth: true }
    TextArea { id: manual; objectName: "globalManualTrackers"; Accessible.name: "全局手动 Tracker"; Layout.fillWidth: true; Layout.preferredHeight: 110; placeholderText: "一行一个 Tracker URL"; wrapMode: Text.Wrap; selectByMouse: true }
    Text { objectName: "globalManualTrackerCounts"; text: "有效 " + root.manualStats.valid + " · 重复 " + root.manualStats.duplicate + " · 无效 " + root.manualStats.invalid + " · 当前模式不可用 " + root.manualStats.unavailable; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    PrimaryButton {
        theme: root.theme; compact: true; text: "清理列表"; objectName: "cleanTrackerDraft"
        enabled: !root.manualStats.error && (root.manualStats.invalid || root.manualStats.duplicate || manual.text !== root.manualStats.clean_text)
        onClicked: {
            const stats = root.manualStats
            manual.text = stats.clean_text
            root.cleanNotice = "草稿已忽略 " + stats.invalid + " 个无效条目、合并 " + stats.duplicate + " 个重复条目"
        }
    }
    Text { text: root.cleanNotice; visible: text.length > 0; color: root.theme.muted; Layout.fillWidth: true; wrapMode: Text.Wrap }
    ScrollView {
        Layout.fillWidth: true; visible: diagnosticText.text.length > 0
        Layout.preferredHeight: Math.min(100, diagnosticText.implicitHeight + 8)
        TextArea { id: diagnosticText; readOnly: true; textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap; text: root.manualStats.error || root.manualStats.diagnostics || ""; color: root.theme.muted }
    }
    Text { visible: manualEnabled.checked && !root.manualStats.valid; text: "没有有效地址，保存后手动来源将关闭。"; color: root.theme.muted; Layout.fillWidth: true }
    Rectangle { Layout.fillWidth: true; height: 1; color: root.theme.border }
    CheckBox { id: urlEnabled; objectName: "globalUrlTrackersEnabled"; text: "自动附加 URL 列表中的 Tracker 到新建的公开 BT 任务"; Layout.fillWidth: true }
    TextField { id: source; objectName: "trackerSourceUrl"; Accessible.name: "Tracker 来源 URL"; Layout.fillWidth: true; placeholderText: "HTTP/HTTPS 来源 URL（无认证）"; selectByMouse: true; onTextEdited: { root.previewUrl = ""; root.controller.cancelSources() } }
    RowLayout {
        Text { text: "列表获取方式"; color: root.theme.text }
        ComboBox { id: route; objectName: "trackerFetchRoute"; model: ["跟随 BT 网络", "使用已配置 HTTP 代理"]; onActivated: { root.previewUrl = ""; root.controller.cancelSources() } }
    }
    Text { visible: route.currentIndex === 1; text: "仅获取 HTTPS 文本，由代理解析来源域名。BT 任务沿用自己的网络设置。"; color: root.theme.muted; Layout.fillWidth: true; wrapMode: Text.Wrap }
    Flow {
        Layout.fillWidth: true; spacing: 8
        PrimaryButton { objectName: "fetchGlobalTrackerSource"; theme: root.theme; text: "获取 / 刷新"; enabled: source.text.length > 0 && !root.controller.busy; onClicked: root.fetchList() }
        PrimaryButton { objectName: "retryTrackerWithProxy"; theme: root.theme; text: "使用已配置代理获取"; visible: route.currentIndex === 0 && root.previewUrl === source.text && root.controller.message.indexOf("Fake-IP") >= 0; enabled: !root.controller.busy; onClicked: { route.currentIndex = 1; root.fetchList() } }
        PrimaryButton { objectName: "trackerSourceExample"; theme: root.theme; text: "填入可编辑示例"; onClicked: { root.controller.cancelSources(); source.text = "https://ngosang.github.io/trackerslist/trackers_all.txt"; root.previewUrl = "" } }
    }
    Text { text: "获取 / 刷新：更新预览与来源缓存。保存设置：提交两个自动附加开关及配置。取消不会启用自动附加。示例和打开页面不会访问网络。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text { objectName: "globalTrackerCacheStatus"; text: root.cache.message + "\n最近成功获取：" + (root.cache.fetched_at ? new Date(root.cache.fetched_at * 1000).toLocaleString() : "未获取") + " · " + (root.cache.cache_valid ? "有效缓存" : "无有效缓存") + " · 有效 " + (root.cache.valid || 0) + " · 重复 " + (root.cache.duplicate || 0) + " · 无效 " + (root.cache.invalid || 0) + " · 当前模式不可用 " + (root.cache.unavailable || 0); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text { text: "本次预览：有效 " + (root.previewData.valid || 0) + " · 重复 " + (root.previewData.duplicate || 0) + " · 无效 " + (root.previewData.invalid || 0) + " · 当前模式不可用 " + (root.previewData.unavailable || 0); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
    Text { text: root.controller.message; textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
    ListView {
        id: preview; objectName: "trackerSourcePreview"; Layout.fillWidth: true; Layout.preferredHeight: count ? 100 : 0; clip: true
        model: root.previewData.labels || []
        ScrollBar.vertical: ScrollBar {}
        delegate: Text { required property string modelData; width: preview.width; height: 28; text: modelData; textFormat: Text.PlainText; elide: Text.ElideMiddle; color: root.theme.text }
    }
    Text { text: "已缓存来源（移除缓存不修改已有任务）"; color: root.theme.muted }
    ListView {
        id: savedSources; objectName: "savedTrackerSources"
        Layout.fillWidth: true; Layout.preferredHeight: Math.min(180, contentHeight)
        clip: true; spacing: 8
        ScrollBar.vertical: ScrollBar {}
        model: root.controller.sources
        delegate: RowLayout {
            required property var modelData
            width: savedSources.width - 14; height: implicitHeight
            Text { text: modelData.label + " · " + (modelData.cache_valid ? "有效缓存" : "无缓存") + " · 有效 " + modelData.valid + " / 重复 " + modelData.duplicate; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; compact: true; text: "移除缓存"; onClicked: root.controller.removeSource(modelData.id) }
        }
    }
    Text { objectName: "btLastSetting"; Accessible.role: Accessible.StaticText; Accessible.name: text; text: "列表获取成功不代表其中所有 Tracker 可用。按实际任务 profile 过滤；SOCKS TCP-only 不使用 UDP，Loopback 不应用外部公共列表，代理失败不回退直连。"; color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
}
