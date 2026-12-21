from __future__ import annotations

import json
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from aidome_gateway import AuthenticationError, GatewayConfig, aidome_token_provider
from aidome_gateway import token_provider as module
from aidome_gateway.auth import resolve_token

SERVER = "https://aidome.example.test"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(module, "_now", c)
    return c


def fake_helper(tmp_path: Path, body: str) -> list[str]:
    """A stand-in for aidome-token: logs its argv, then runs ``body``."""
    script = tmp_path / "fake_aidome_token.py"
    script.write_text(
        textwrap.dedent(
            """\
            import json, sys
            from pathlib import Path
            log = Path(__file__).with_suffix(".log")
            calls = log.read_text().splitlines() if log.exists() else []
            calls.append(json.dumps(sys.argv[1:]))
            log.write_text("\\n".join(calls) + "\\n")
            n = len(calls)
            """
        )
        + textwrap.dedent(body)
    )
    return [sys.executable, "-I", str(script)]


def calls(tmp_path: Path) -> list[list[str]]:
    log = tmp_path / "fake_aidome_token.log"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def token_json(lifetime: int = 3600) -> str:
    return (
        "print(json.dumps({'access_token': f'token-{n}', 'token_type': 'Bearer', "
        f"'expires_in': {lifetime}}}))\n"
    )


def test_runs_the_helper_once_and_caches_the_token(tmp_path: Path, clock: Clock) -> None:
    provider = aidome_token_provider(SERVER, command=fake_helper(tmp_path, token_json()))
    assert provider() == "token-1"
    assert provider() == "token-1"
    assert calls(tmp_path) == [["--format", "json", f"--server={SERVER}"]]


def test_refreshes_once_within_the_margin_of_expiry(tmp_path: Path, clock: Clock) -> None:
    provider = aidome_token_provider(
        SERVER, command=fake_helper(tmp_path, token_json(600)), refresh_margin=60
    )
    assert provider() == "token-1"
    clock.now += 539
    assert provider() == "token-1"
    clock.now += 1
    assert provider() == "token-2"
    assert len(calls(tmp_path)) == 2


def test_a_token_shorter_than_the_margin_is_not_cached(tmp_path: Path, clock: Clock) -> None:
    provider = aidome_token_provider(
        SERVER, command=fake_helper(tmp_path, token_json(30)), refresh_margin=60
    )
    assert provider() == "token-1"
    assert provider() == "token-2"


def test_without_a_server_the_helper_reads_aidome_server(tmp_path: Path, clock: Clock) -> None:
    provider = aidome_token_provider(
        command=fake_helper(tmp_path, token_json()), extra_args=("--device-code",)
    )
    provider()
    assert calls(tmp_path) == [["--format", "json", "--device-code"]]


def test_a_server_starting_with_a_dash_stays_one_argument(tmp_path: Path, clock: Clock) -> None:
    provider = aidome_token_provider("--logout", command=fake_helper(tmp_path, token_json()))
    provider()
    assert calls(tmp_path) == [["--format", "json", "--server=--logout"]]


def test_works_as_a_gateway_config_provider(tmp_path: Path, clock: Clock) -> None:
    config = GatewayConfig(
        "https://gateway.example.test/v1",
        aidome_token_provider(SERVER, command=fake_helper(tmp_path, token_json())),
    )
    assert resolve_token(config.token_provider) == "token-1"


def test_concurrent_callers_share_one_sign_in(tmp_path: Path, clock: Clock) -> None:
    body = "import time\ntime.sleep(0.3)\n" + token_json()
    provider = aidome_token_provider(SERVER, command=fake_helper(tmp_path, body))
    results: list[str] = []
    threads = [threading.Thread(target=lambda: results.append(provider())) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["token-1"] * 4
    assert len(calls(tmp_path)) == 1


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("sys.exit(3)\n", "exit code 3"),
        ("print('not json')\n", "not JSON"),
        ("print('[1]')\n", "not a token"),
        ("print(json.dumps({'expires_in': 60}))\n", "no access token"),
        ("print(json.dumps({'access_token': '', 'expires_in': 60}))\n", "no access token"),
        ("print(json.dumps({'access_token': 'secret-value'}))\n", "no token lifetime"),
        (
            "print(json.dumps({'access_token': 'secret-value', 'expires_in': True}))\n",
            "no token lifetime",
        ),
        (
            "print(json.dumps({'access_token': 'secret-value', 'expires_in': '60'}))\n",
            "no token lifetime",
        ),
    ],
)
def test_failures_raise_without_the_token(
    tmp_path: Path, clock: Clock, body: str, message: str
) -> None:
    provider = aidome_token_provider(SERVER, command=fake_helper(tmp_path, body))
    with pytest.raises(AuthenticationError, match=message) as info:
        provider()
    assert "secret-value" not in str(info.value)
    assert info.value.__cause__ is None


def test_a_failure_is_not_cached(tmp_path: Path, clock: Clock) -> None:
    body = "if n == 1:\n    sys.exit(1)\n" + token_json()
    provider = aidome_token_provider(SERVER, command=fake_helper(tmp_path, body))
    with pytest.raises(AuthenticationError):
        provider()
    assert provider() == "token-2"


def test_a_missing_helper_says_so(tmp_path: Path, clock: Clock) -> None:
    provider = aidome_token_provider(SERVER, command=str(tmp_path / "no-such-aidome-token"))
    with pytest.raises(AuthenticationError, match="not found"):
        provider()


def test_a_helper_that_hangs_times_out(tmp_path: Path, clock: Clock) -> None:
    body = "import time\ntime.sleep(30)\n"
    provider = aidome_token_provider(SERVER, command=fake_helper(tmp_path, body), timeout=0.5)
    with pytest.raises(AuthenticationError, match="in time"):
        provider()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"server": ""},
        {"server": "  "},
        {"command": ()},
        {"command": ("",)},
        {"refresh_margin": -1},
        {"timeout": 0},
    ],
)
def test_rejects_bad_arguments(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        aidome_token_provider(**kwargs)  # type: ignore[arg-type]
