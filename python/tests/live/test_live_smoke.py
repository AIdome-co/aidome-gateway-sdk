from __future__ import annotations

import os

import pytest

from aidome_gateway import GatewayClient, GatewayConfig


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("AIDOME_GATEWAY_LIVE") != "1", reason="live suite is opt-in")
def test_live_model_list_against_authorized_gateway() -> None:
    base_url = os.environ.get("AIDOME_GATEWAY_BASE_URL")
    token = os.environ.get("AIDOME_GATEWAY_TOKEN")
    if not base_url or not token:
        pytest.skip(
            "set AIDOME_GATEWAY_BASE_URL and AIDOME_GATEWAY_TOKEN for an authorized test instance"
        )
    with GatewayClient(GatewayConfig(base_url, lambda: token)) as client:
        result = client.list_models()
    assert result.object == "list"
