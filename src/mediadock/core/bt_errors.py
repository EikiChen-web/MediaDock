"""User-facing BT errors contain fixed messages, never native exception text."""


class BtInputError(ValueError):
    pass
