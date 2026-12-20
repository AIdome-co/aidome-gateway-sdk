"""The helper against the shared discovery fixture in ``contracts/fixtures``."""

import io
import json
from pathlib import Path

from aidome_token import cli

FIXTURE = (
    Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "client-discovery-entra.json"
)
TENANT = "3c8e5a1d-4b2f-4e6a-9d7c-1f0b2a3e4d5c"
CLIENT = "6e1f4c2a-0b5d-4e8f-9a3c-7d2b1e0f9c8a"


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _App:
    def __init__(self, client_id, authority):
        self.client_id = client_id
        self.authority = authority
        self.device_scopes = None
        self.token_cache = self

    def search(self, credential_type, query=None):
        return []

    def get_accounts(self, username=None):
        return []

    def initiate_device_flow(self, scopes):
        self.device_scopes = scopes
        return {"user_code": "ABCD", "message": "enter ABCD"}

    def acquire_token_by_device_flow(self, flow):
        return {"access_token": "eyJ.fixture", "expires_in": 3599}


def test_the_fixture_signs_in_to_its_tenant_as_its_client_with_its_scope():
    body = FIXTURE.read_bytes()
    seen_urls = []
    apps = []

    def opener(request, timeout):
        seen_urls.append(request.full_url)
        return _Response(body)

    def factory(client_id, authority):
        apps.append(_App(client_id, authority))
        return apps[-1]

    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        ["--server", json.loads(body)["api_base"]],
        opener=opener,
        app_factory=factory,
        stdout=out,
        stderr=err,
    )

    assert code == 0, err.getvalue()
    assert out.getvalue() == "eyJ.fixture"
    assert seen_urls == ["https://gateway.example.test/.well-known/aidome-client.json"]
    assert apps[0].client_id == CLIENT
    assert apps[0].authority == f"https://login.microsoftonline.com/{TENANT}"
    assert apps[0].device_scopes == [f"{CLIENT}/.default"]
