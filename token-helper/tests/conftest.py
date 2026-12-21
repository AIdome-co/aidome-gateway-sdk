import http.client
import threading
from urllib.parse import parse_qs, urlencode, urlparse

import pytest

from aidome_token import loopback


class FakeBrowser:
    """Opens the sign-in URL the way a user's browser would: the identity
    provider then redirects to the loopback with each answer in ``answers``.

    An answer is a dict of query parameters; ``state`` is copied from the
    sign-in URL unless the answer sets it, and ``_path`` replaces the redirect
    path. ``None`` sends nothing.
    """

    def __init__(self, *answers):
        self.answers = list(answers) or [{"code": "the-code"}]
        self.urls = []
        self.statuses = []
        self.pages = []
        self.threads = []

    @property
    def params(self):
        return {k: v[0] for k, v in parse_qs(urlparse(self.urls[-1]).query).items()}

    def __call__(self, url):
        self.urls.append(url)
        thread = threading.Thread(target=self._redirect, args=(self.params,), daemon=True)
        thread.start()
        self.threads.append(thread)
        return True

    def _redirect(self, params):
        redirect = urlparse(params["redirect_uri"])
        for answer in self.answers:
            if answer is None:
                continue
            query = {"state": params["state"], **answer}
            path = query.pop("_path", loopback.REDIRECT_PATH)
            # http.client, not urllib: no proxy between the browser and the loopback.
            conn = http.client.HTTPConnection(redirect.hostname, redirect.port, timeout=5)
            conn.request("GET", f"{path}?{urlencode(query)}")
            response = conn.getresponse()
            self.statuses.append(response.status)
            self.pages.append(response.read().decode())
            conn.close()

    def join(self):
        for thread in self.threads:
            thread.join(5)


@pytest.fixture
def fake_browser():
    return FakeBrowser


@pytest.fixture
def any_port(monkeypatch):
    """Listen on a port the OS picks, so tests never collide on 53682."""
    monkeypatch.setattr(loopback, "REDIRECT_PORT", 0)
