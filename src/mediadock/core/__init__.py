"""MediaDock core process, parsing and network primitives."""

from .analyzer import (
    AnalysisOptions,
    AnalysisResult,
    Analyzer,
    MediaAnalyzer,
    build_analysis_arguments,
    normalize_analysis_payload,
)
from .command_builder import CommandBuilder, DownloadOptions, ProcessCommand
from .downloader import (
    DownloadController,
    DownloadManager,
    DownloadProcessManager,
    DownloadRun,
    Downloader,
)
from .error_classifier import ClassifiedError, ErrorClassifier, ErrorCode, classify_error
from .network_checker import (
    BILIBILI_CONNECTIVITY_TEST_URL,
    YOUTUBE_CONNECTIVITY_TEST_URL,
    ConnectivityProbe,
    NetworkCheckResult,
    NetworkChecker,
    check_proxy_port,
    is_proxy_available,
)
from .process_manager import ProcessManager, ProcessSpec, QT_AVAILABLE
from .progress_parser import (
    AFTER_PREFIX,
    BEFORE_PREFIX,
    INFO_PREFIX,
    PROGRESS_PREFIX,
    PROGRESS_TEMPLATE,
    InfoEvent,
    ProgressParser,
    ProgressSnapshot,
    parse_info_line,
    parse_progress_line,
    sanitize_log_line,
)
from .playlist import canonical_single_video_url, normalize_playlist_payload

__all__ = [
    "AFTER_PREFIX",
    "BEFORE_PREFIX",
    "BILIBILI_CONNECTIVITY_TEST_URL",
    "INFO_PREFIX",
    "PROGRESS_PREFIX",
    "PROGRESS_TEMPLATE",
    "QT_AVAILABLE",
    "YOUTUBE_CONNECTIVITY_TEST_URL",
    "AnalysisOptions",
    "AnalysisResult",
    "Analyzer",
    "ClassifiedError",
    "CommandBuilder",
    "ConnectivityProbe",
    "DownloadController",
    "DownloadManager",
    "DownloadOptions",
    "DownloadProcessManager",
    "DownloadRun",
    "Downloader",
    "ErrorClassifier",
    "ErrorCode",
    "InfoEvent",
    "MediaAnalyzer",
    "NetworkCheckResult",
    "NetworkChecker",
    "ProcessManager",
    "ProcessCommand",
    "ProcessSpec",
    "ProgressParser",
    "ProgressSnapshot",
    "build_analysis_arguments",
    "canonical_single_video_url",
    "check_proxy_port",
    "classify_error",
    "is_proxy_available",
    "normalize_analysis_payload",
    "normalize_playlist_payload",
    "parse_info_line",
    "parse_progress_line",
    "sanitize_log_line",
]
