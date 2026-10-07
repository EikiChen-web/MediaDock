"""User-facing BT errors contain fixed messages, never native exception text."""


class BtInputError(ValueError):
    pass


class BtMetainfoError(BtInputError):
    code = "invalid_metainfo"


class BtUnsupportedMetainfo(BtMetainfoError):
    code = "unsupported_metainfo"


class BtRemoteError(RuntimeError):
    """Allowlisted optional error classification on the existing IPC envelope."""
    def __init__(self, message, code="native_host_failure"):
        super().__init__(message)
        self.code = code if code in {"invalid_metainfo", "unsupported_metainfo"} else "native_host_failure"
