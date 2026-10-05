"""The queue's small process-manager contract, with unchanged video delegation."""
from mediadock.core.file_transfer import engine_id


class DownloadEngineRouter:
    def __init__(self, video, files):
        self.video = video
        self.files = files
        self.queue = None

    def set_queue(self, queue):
        self.queue = queue
        self.video.set_queue(queue)
        self.files.set_queue(queue)

    def start_task(self, task):
        engine = engine_id(task)
        if engine == "yt_dlp":
            return self.video.start_task(task)
        if engine == "aria2_http":
            return self.files.start_task(task)
        raise ValueError("不支持的下载引擎：任务未启动")

    def prepare_stop(self, task_id, mode):
        self.video.prepare_stop(task_id, mode)
        self.files.prepare_stop(task_id, mode)

    def stop_task(self, task_id):
        if self.files.is_running(task_id):
            self.files.stop_task(task_id)
        else:
            self.video.stop_task(task_id)

    def is_running(self, task_id):
        return self.video.is_running(task_id) or self.files.is_running(task_id)

    @property
    def has_active_processes(self):
        return self.video.has_active_processes or self.files.has_active_processes

    def close(self):
        self.files.close()
        self.video.close()
