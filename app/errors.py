from __future__ import annotations


class RouterError(Exception):
    """Base for errors crossing the router boundary.

    ``code`` is the stable machine-readable identifier exposed to callers;
    ``huawei_code`` carries the router's own numeric error code when available.
    """

    http_status = 502
    code = "router_error"
    retryable = False

    def __init__(self, message: str, *, huawei_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.huawei_code = huawei_code


class RouterUnreachableError(RouterError):
    http_status = 502
    code = "router_unreachable"


class RouterTimeoutError(RouterError):
    http_status = 504
    code = "router_timeout"
    retryable = True


class RouterAuthFailedError(RouterError):
    http_status = 502
    code = "router_auth_failed"


class RouterSessionError(RouterError):
    http_status = 502
    code = "router_session_error"
    retryable = True


class RouterBusyError(RouterError):
    http_status = 503
    code = "router_busy"
    retryable = True


class RouterNotSupportedError(RouterError):
    http_status = 502
    code = "router_not_supported"


class RouterUpstreamError(RouterError):
    http_status = 502
    code = "router_upstream_error"


class RouterBusyLockError(RouterBusyError):
    """Raised when the serialized router lock cannot be acquired in time."""

    code = "router_busy"


class RateLimitedError(Exception):
    """Raised when a principal exceeds its SMS send rate limit."""

    http_status = 429
    code = "rate_limited"

    def __init__(self, message: str = "SMS send rate limit exceeded") -> None:
        super().__init__(message)
        self.message = message
