import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    objectName: "btDetailsDialog"
    required property var theme
    required property var backend
    readonly property var details: backend.btDetails
    modal: true; title: "BT 任务详情"
    width: Math.min(850, parent.width - 32); height: Math.min(720, parent.height - 32)
    anchors.centerIn: parent
    background: Rectangle { color: root.theme.surface; border.color: root.theme.border; radius: root.theme.radiusLarge }
    contentItem: ColumnLayout {
        Text { text: root.details.name || "任务已移除"; textFormat: Text.PlainText; color: root.theme.text; elide: Text.ElideMiddle; Layout.fillWidth: true }
        ScrollView {
            id: summary; clip: true; contentWidth: availableWidth; Layout.fillWidth: true; Layout.preferredHeight: Math.min(300, root.height * 0.46)
            ColumnLayout {
                width: summary.availableWidth; spacing: 8
                Text { text: "libtorrent " + (root.details.version || "—") + " · 引擎版本 " + (root.details.host_version || "—"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { objectName: "btTaskState"; text: "任务：" + (root.details.status_text || "无记录") + " · " + (root.details.engine_phase_label || "引擎阶段") + "：" + (root.details.engine_phase_text || "无记录"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                TextEdit { text: JSON.stringify(root.details.hashes || {}); readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText; color: root.theme.muted; wrapMode: TextEdit.WrapAnywhere; Layout.fillWidth: true }
                Text { objectName: "btRecoveryAndTracker"; text: "恢复：" + (root.details.resume_text || "无记录") + " · Tracker：" + (root.details.tracker_state_text || "无记录") + " · " + (root.details.tracker_error_text || "暂无错误记录"); color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: "已下载有效数据：" + (root.details.downloaded || 0) + " B · 累计上传有效数据：" + (root.details.uploaded || 0) + " B · 分享率：" + (root.details.share_ratio_text || "不可用"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text {
                    objectName: "btGlobalRateDetails"
                    text: "BT 全局会话设定 · 下载：" + (root.details.download_limit_text || "无记录") + " · 上传：" + (root.details.upload_limit_text || "无记录") + " · "
                        + ((root.details.rate_status || {}).state === "applied" ? "引擎已确认" : (root.details.rate_status || {}).state === "failed" ? "应用失败，请到 BT 设置重试" : "待引擎确认；启动时应用")
                    color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                Text { text: root.details.full_seed ? "完整内容可用；是否上传由当前任务状态决定" : "仅所选内容；不是完整副本"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: (root.details.connections_current ? "当前连接：" : "最后观测：") + "下载方 " + (root.details.connected_downloaders || 0) + " · 做种方 " + (root.details.connected_seeds || 0) + "（不是全网数量）"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: "任务网络模式：" + root.backend.displayCode("network", root.details.network || ""); textFormat: Text.PlainText; color: root.theme.muted; wrapMode: Text.WrapAnywhere; Layout.fillWidth: true }
                Text { objectName: "btDhtExplanation"; text: (root.details.dht_text || "DHT状态无记录") + " · " + (root.details.private ? "PEX已禁用（私有种子限制）" : (root.details.profile || {}).pex ? "PEX已启用" : "PEX已禁用"); color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: "Tracker 配置版本 / 引擎确认：" + (root.details.tracker_revision || 0) + " / " + (root.details.tracker_applied === null ? "待确认" : root.details.tracker_applied === undefined ? "未知" : root.details.tracker_applied); color: root.theme.muted; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { objectName: "btLayoutDetails"; text: "目录模式：" + (root.details.layout_mode_text || "自然目录") + " · 保存位置：" + (root.details.save_location || "未记录"); textFormat: Text.PlainText; color: root.theme.text; wrapMode: Text.WrapAnywhere; Layout.fillWidth: true }
                Text { objectName: "btSeedingDetails"; text: "做种策略：" + (root.details.seeding_policy_text || "—") + " · 累计上传：" + (root.details.uploaded_text || "0 B") + " · 分享率：" + (root.details.share_ratio_text || "不可用") + " · 上传速率：" + (root.details.upload_rate_text || "0 B/s") + " · 已做种：" + (root.details.seeding_elapsed_text || "0:00") + " · 剩余：" + (root.details.seeding_remaining_text || "—"); color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { visible: root.details.private || false; text: "私有种子：仅授权 Tracker；其他节点发现和手动节点已禁用。"; color: root.theme.text; wrapMode: Text.Wrap; Layout.fillWidth: true }
                Text { text: root.details.error || ""; visible: text.length > 0; textFormat: Text.PlainText; color: root.theme.warning; wrapMode: Text.Wrap; Layout.fillWidth: true }
            }
        }
        ListView {
            id: tree; objectName: "btDetailsFiles"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 80; clip: true; reuseItems: true; model: root.backend.btDetailFiles
            ScrollBar.vertical: ScrollBar {}
            delegate: Text { width: tree.width; height: Math.max(28, implicitHeight); text: (model.checkState === 1 ? "− " : model.checkState === 2 ? "☑ " : "☐ ") + model.path + "  " + model.progressBytes + " / " + model.bytes + " B"; textFormat: Text.PlainText; color: root.theme.text; wrapMode: Text.WrapAnywhere }
        }
        RowLayout {
            PrimaryButton { theme: root.theme; text: "复制脱敏诊断"; onClicked: root.backend.copyBtDiagnostics() }
            PrimaryButton { objectName: "btDetailsOpenFolder"; visible: !!(root.details.task_id); theme: root.theme; text: "打开目录"; onClicked: root.backend.openTaskFolder(root.details.task_id) }
            Item { Layout.fillWidth: true }
            PrimaryButton { theme: root.theme; text: "关闭"; onClicked: root.close() }
        }
    }
}
