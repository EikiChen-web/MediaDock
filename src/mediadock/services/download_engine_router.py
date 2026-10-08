"""The queue's small process-manager contract, with unchanged video delegation."""
from mediadock.core.file_transfer import engine_id


class DownloadEngineRouter:
    def __init__(self, video, files, bt=None):
        self.video = video
        self.files = files
        self.bt = bt
        self.queue = None

    def set_queue(self, queue):
        self.queue = queue
        typed = getattr(queue, "queue_for", None)
        self.video.set_queue(typed("video") if typed else queue)
        self.files.set_queue(typed("http") if typed else queue)
        if self.bt is not None:
            self.bt.set_queue(typed("bt") if typed else queue)

    def start_task(self, task):
        engine = engine_id(task)
        if engine == "yt_dlp":
            return self.video.start_task(task)
        if engine == "aria2_http":
            return self.files.start_task(task)
        if engine == "libtorrent_bt" and self.bt is not None:
            return self.bt.start_task(task)
        raise ValueError("不支持的下载引擎：任务未启动")

    def admission_reason(self, task):
        if engine_id(task) == "libtorrent_bt" and self.bt:
            return self.bt.admission_reason(task)
        return ""

    def prepare_stop(self, task_id, mode):
        self.video.prepare_stop(task_id, mode)
        self.files.prepare_stop(task_id, mode)
        if self.bt is not None:
            self.bt.prepare_stop(task_id, mode)

    def stop_task(self, task_id):
        if self.bt is not None and self.bt.is_running(task_id):
            self.bt.stop_task(task_id)
        elif self.files.is_running(task_id):
            self.files.stop_task(task_id)
        else:
            self.video.stop_task(task_id)

    def resume_after_stop(self, task_id, mode, start=True):
        return self.files.resume_after_stop(task_id, mode, start) if self.files.is_running(task_id) else False

    def is_running(self, task_id):
        return self.video.is_running(task_id) or self.files.is_running(task_id) or bool(self.bt and self.bt.is_running(task_id))

    @property
    def has_active_processes(self):
        return self.video.has_active_processes or self.files.has_active_processes or bool(self.bt and self.bt.has_active_processes)

    def close(self):
        if self.bt is not None:
            self.bt.close()
        self.files.close()
        self.video.close()
