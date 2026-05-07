"""Long-lived HTTP session with User-Agent rotation and jittered delays.

Why a class instead of `requests.get(...)`?
- Keeps a TCP/TLS connection pool open across many requests (Keep-Alive).
- Centralizes retry, timeout, and politeness logic.
- Makes it trivial to swap in `httpx` or a Playwright-backed client later
  without editing every call site.
"""
from __future__ import annotations

import random
import time
from typing import Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


DEFAULT_USER_AGENTS = [
    # Modern desktop UAs. Update periodically.
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:124.0) Gecko/20100101 Firefox/124.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0",
]


class HttpSession:
    def __init__(
        self,
        user_agents: Optional[list[str]] = None,
        min_delay: float = 0.5,
        max_delay: float = 1.5,
        timeout: float = 10.0,
        pool_size: int = 20,
    ) -> None:
        self.user_agents = user_agents or DEFAULT_USER_AGENTS
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.timeout = timeout
        self._last_request_at = 0.0

        self.session = requests.Session()
        retry = Retry(
            total=2,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET", "HEAD"),
        )
        adapter = HTTPAdapter(
            pool_connections=pool_size,
            pool_maxsize=pool_size,
            max_retries=retry,
        )
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def _jittered_sleep(self) -> None:
        elapsed = time.time() - self._last_request_at
        delay = random.uniform(self.min_delay, self.max_delay)
        if elapsed < delay:
            time.sleep(delay - elapsed)

    def _headers(self, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
        headers = {
            "User-Agent": random.choice(self.user_agents),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
            "Connection": "keep-alive",
        }
        if extra:
            headers.update(extra)
        return headers

    def get(
        self,
        url: str,
        *,
        headers: Optional[dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> requests.Response:
        self._jittered_sleep()
        response = self.session.get(
            url,
            headers=self._headers(headers),
            timeout=timeout or self.timeout,
        )
        self._last_request_at = time.time()
        response.raise_for_status()
        return response

    def close(self) -> None:
        self.session.close()
