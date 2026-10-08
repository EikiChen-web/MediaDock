"""User-facing BT errors contain fixed messages, never native exception text."""


class BtInputError(ValueError):
    pass


class BtMetainfoError(BtInputError):
    code = "invalid_metainfo"


class BtUnsupportedMetainfo(BtMetainfoError):
    code = "unsupported_metainfo"


class BtInvalidTracker(BtInputError):
    code = "invalid_tracker"


class BtUnsupportedTracker(BtInputError):
    code = "unsupported_tracker"


class BtProfileTrackerUnavailable(BtInputError):
    code = "profile_tracker_unavailable"


class BtRemoteError(RuntimeError):
    """Allowlisted optional error classification on the existing IPC envelope."""
    def __init__(self, message, code="native_host_failure"):
        super().__init__(message)
        self.code = code if code in {"invalid_metainfo", "unsupported_metainfo", "invalid_tracker",
                                    "unsupported_tracker", "profile_tracker_unavailable"} else "native_host_failure"
