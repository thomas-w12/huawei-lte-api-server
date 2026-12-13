from __future__ import annotations

import requests


class ProxiedSession(requests.Session):
    """A requests.Session routed via a proxy (e.g. socks5h://127.0.0.1:25344).

    Subclassing requests.Session means instances can be passed straight to
    huawei-lte-api's Connection(requests_session=...) -- every request it
    makes (CSRF init, login, API calls) then goes through the proxy. It also
    inherits Session's context-manager/close() behaviour for free.

    trust_env=False so ambient HTTP_PROXY/NO_PROXY env vars cannot silently
    bypass (or hijack) the proxy -- NO_PROXY containing 192.168.8.1 is a
    common trap that would make requests connect directly and hang.
    """

    def __init__(self, proxy_url: str | None = None) -> None:
        super().__init__()
        self.proxy_url = proxy_url
        self.trust_env = False
        if proxy_url:
            # socks5h:// = resolve DNS at the proxy end. Both schemes are set
            # even though the router URL is plain http.
            self.proxies = {"http": proxy_url, "https": proxy_url}
