# Gateway SDK API coverage evidence

## Verified repositories

- SDK base: `AIdome-co/aidome-gateway-sdk` `origin/main` `0ccf86ea58846c664ad121ab16c6359470ea6ee5`.
- Core source: `AIdome-co/aidome-core` `origin/main` `7d544db37af0330fb2cf2e704f0a858f38a30ae6`.
- Existing callers: no references to these SDK packages were found in the checked-out AIdome sibling repositories during the prior audit. Public SDK exports and caller compatibility are the affected contract.
- The source audit included merged Core PRs #3954, #3956, #3957, #3958, #3960, #3963, #3964, #3965, #3966, #3968, and #3969, plus current route tables and handlers. #3965 explicitly limits exposed tool annotations to four boolean hints.

## Before / after API matrix

| Surface | Before | After at pinned Core | Evidence |
|---|---|---|---|
| Model list/retrieve/info | Scalar-only `extra`; nested metadata was dropped | Typed optional pricing and supported parameters; model-info rows preserve approved capability and per-token cost fields | `SOURCE_VERIFIED`, `FIXTURE_TESTED` |
| Chat, Responses, Embeddings, Anthropic Messages | Native SDK calls | Preserved native SDK calls and existing regressions | `SOURCE_VERIFIED`, `FIXTURE_TESTED` |
| Rerank/FIM/model-info | No implementation | Typed rerank validation, FIM request/stream/cancel, model-info response | `SOURCE_VERIFIED`, `FIXTURE_TESTED` |
| MCP stateless tools/resources | Tool annotations explicitly dropped | Public tool title, input schema and four Core boolean annotations preserved; output schema remains absent in Core | `SOURCE_VERIFIED`, `FIXTURE_TESTED`, `PARTIAL` for output schema |
| MCP session transport | Facade only | Core endpoint is stateless JSON-RPC, fixed `2024-11-05`; no session IDs, GET SSE, DELETE, or version negotiation. Official session client is blocked. | `PARTIAL`, `BLOCKED` |

## Mounted Core surfaces not represented by SDK helpers

The Core FastAPI v1 router mounts models, chat, completions, embeddings, Messages and token counting, files/uploads/batches, media (images/audio), and Responses (create, retrieve, delete, input items, cancel, submit tool outputs). This SDK uses native OpenAI/Anthropic clients for supported provider dialects but does not qualify each endpoint/profile. The backend mounts MCP admin/runtime/proxy, session list/detail, monitoring/overview, governance sparkline, provider health/circuits, tool-control and IBAC, effective permissions, unknown-tool observations, overrides, and trusted-issuer status. Only MCP JSON-RPC helpers and a separate read-only MCP server listing exist here. No direct provider path, policy engine, or SDK claim is added for the remaining endpoints.

Core PR #3954 exposes supported parameters and function-calling metadata through `/v1/models` and `/v1/model/info`; #3958 adds per-token pricing; #3956/#3969 mount reranking including self-hosted custom endpoints; #3963/#3968 mount FIM including self-hosted support. Those paths are present at the fetched default-branch SHA. Core's `/v1/model/info` and `/v1/models` are allowlisted to public metadata so credentials and deployment details are excluded. SDK fixtures cover synthetic response contracts; provider and self-hosted live profiles remain unqualified.

## Security and qualification

- Sensitive nested metadata keys including credentials and provider configuration are dropped. Missing pricing is `None`/`undefined`; explicit zero remains zero.
- Provider-qualified IDs are not normalized. Model capabilities are never inferred.
- Model type and embedding dimensions are not in Core's current public metadata allowlist and are not fabricated by the SDK.
- MCP annotations are untrusted descriptive hints and are not consulted by SDK authorization or execution.
- Runtime, inference, and administrator credentials stay separate. POST calls are never retried automatically.
- Synthetic fixtures are not live qualification. No authorized nonproduction instance was available.
- Core work is read-only. Required server fixes: mount and document the requested three inference routes (or correct the capability expectation), and implement the official-compatible MCP session/version/stream lifecycle if session support is required.

## Existing CI failure investigation

SDK PR #1's GitHub Actions run `50493840776` showed Python 3.11, Python 3.12, and Node 22 jobs as failed. GitHub returned no job steps and its job-log artifact endpoint returned 404 `BlobNotFound` for all three jobs. Failure causes therefore could not be established from available diagnostics; no cause is inferred here.
