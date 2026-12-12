"""A minimal UniFi OS console client for the live stack scripts and suite.

Standard library only, so the stack scripts run with any python3 before the test
dependencies are installed. Certificate checks are off: the throwaway console
serves a self-signed certificate on loopback.
"""

from __future__ import annotations

import http.client
import http.cookiejar
import json
import ssl
import sys
import time
import urllib.error
import urllib.request

TIMEOUT = 30


class Console:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        self.cookies = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(self.cookies),
        )
        self.csrf = ""

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        """Return the status and the decoded JSON body (or the raw text)."""
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        request = urllib.request.Request(
            self.url + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers=headers,
        )
        try:
            response = self._opener.open(request, timeout=TIMEOUT)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            # The console sends a fresh CSRF token on most answers, and a write
            # without the current one is refused.
            for name, value in response.headers.items():
                if name.lower() in ("x-csrf-token", "x-updated-csrf-token") and value:
                    self.csrf = value
            text = response.read().decode()
            try:
                return response.status, json.loads(text)
            except ValueError:
                return response.status, text

    def call_when_ready(
        self, method: str, path: str, body: dict | None = None, attempts: int = 40, interval: float = 15.0
    ) -> tuple[int, object]:
        """Call once the service behind path answers with JSON.

        A refused connection, a timeout, a gateway error or an HTML placeholder all
        mean the service is still starting. Any other answer, a refusal included,
        is returned as it is.
        """
        last: tuple[int, object] = (0, "")
        for attempt in range(attempts):
            try:
                status, body_ = self.call(method, path, body)
                if status not in (502, 503, 504) and not isinstance(body_, str):
                    return status, body_
                last = (status, body_)
            # OSError covers refusals, URLError and read timeouts (socket.timeout on 3.9).
            except (OSError, http.client.HTTPException) as error:
                last = (0, str(error))
            if attempt + 1 < attempts:
                print(f"{path} is not ready ({str(last[1])[:80]!r}); retrying", file=sys.stderr)
                time.sleep(interval)
        return last

    def login(self, username: str, password: str, token: str = "") -> tuple[int, object]:
        return self.call(
            "POST",
            "/api/auth/login",
            {"username": username, "password": password, "token": token, "rememberMe": False},
        )

    def cookie(self, name: str) -> str:
        return next((cookie.value for cookie in self.cookies if cookie.name == name), "")
