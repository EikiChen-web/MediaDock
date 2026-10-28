"""Presentation-only Chinese labels; wire/storage codes remain unchanged."""

LABELS = {
    'status': {'pending': '等待', 'analyzing': '分析中', 'waiting_network': '等待网络',
        'downloading': '下载中', 'checking': '校验中', 'sharing': '分享中', 'merging': '合并中',
        'paused': '已暂停', 'completed': '已完成', 'cancelled': '已取消', 'failed': '失败', 'skipped': '已跳过'},
    'bt_phase': {'metadata': '获取元数据', 'preview_metadata': '获取元数据',
        'waiting_selection': '等待选择', 'pending': '等待', 'waiting_peers': '等待节点',
        'checking': '校验中', 'downloading': '下载中', 'sharing': '分享中', 'paused': '已暂停',
        'completed': '已完成', 'cancelled': '已取消', 'failed': '失败', 'unknown': '状态待确认'},
    'resume': {'none': '未使用断点', 'missing': '无已保存断点',
        'loaded_rechecking': '已加载断点，重新校验中', 'corrupt_rechecking': '断点不可用，重新校验中',
        '未运行': '未运行'},
    'tracker': {'idle': '尚未通告', 'retrying': '重试中', 'announcing': '通告中', 'ok': '已收到响应'},
    'network': {'loopback': '仅本机', 'direct': '直连', 'socks5': 'SOCKS5 代理'},
    'failure': {'unknown': '原因待确认', 'http': 'HTTP 请求失败', 'network': '网络错误',
        'timeout': '连接超时', 'rpc': '引擎通信失败', 'download': '下载阶段',
        'analysis': '分析阶段', 'analyze': '分析阶段', 'ffmpeg': '媒体处理阶段'},
}


def display_code(group, value):
    if value is None or value == '':
        return '未记录'
    return LABELS.get(group, {}).get(str(value), '未识别状态（可复制诊断）')
