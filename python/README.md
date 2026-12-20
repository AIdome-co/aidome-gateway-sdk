# aidome-gateway-sdk (Python)

See the repository [README](../README.md) and [Python quickstart](../docs/quickstart-python.md) for installation, configuration, examples, and current support limits.

This prerelease package is intended for local evaluation. It has not been qualified against a licensed AIdome Gateway instance.

The client exposes typed rerank, FIM completion and FIM SSE methods, plus `/v1/model/info` and model-list pricing/capability metadata. MCP tool records preserve Core's four boolean annotations as descriptive hints only. Full MCP sessions are blocked by the Core transport contract; see the root compatibility matrix.
