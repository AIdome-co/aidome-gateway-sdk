# Gateway SDK source and coverage evidence

This private evidence file records what the SDK implements against the inspected default-branch source. The source refs are pinned below; a route being mounted is not proof of provider/profile parity or live qualification.

## Repository and source pins

- Target: `AIdome-co/aidome-gateway-sdk`, default branch `main` at initial commit `1d754d3a9f145d4e3725353180a90ad89f3d8a2e` (only `LICENSE`). No SDK imports or callers were found in the checked-out Core, client-suite, Exposure, Edge, docs, infrastructure, or cloud repositories.
- Core default branch: `33c07b90d71bae820bfbde11b7523797e06d490f` (`origin/main`), checked read-only. The v1 router includes chat, models, completions, embeddings, Messages, files, media, Responses, and videos (`services/core/aidome-llm-stack/services/gateway/src/api/v1/__init__.py:18-28`).
- Docs default branch: `88b4bbd9b0d2e304338d4709508a3c55fb6d66e4` (`origin/main`), checked read-only. Exact provider-qualified and `aidome/` IDs, OpenAI-compatible model routes, Anthropic Messages auth/version header, reasoning metadata, and policy-block errors are in `docs/gateway/api-reference.md`.
- Source PRs #3122 and #3204 on Core remain open. No SDK behavior relies on either PR.

## Operation matrix

| Operation | Source evidence | Credential / behavior | Evidence state |
|---|---|---|---|
| Model list | Core `api/v1/models.py:31-67`; docs model metadata section | Exact accessible model IDs returned by Core; native list is tenant/token-scoped | Source confirmed; fixture tested; live blocked |
| Model retrieve | Core `api/v1/models.py:79-96` uses `/{model_id:path}` | Nested slashes are part of the model ID; SDK encodes it as one URL segment and does not normalize it | Source confirmed; fixture tested; live blocked |
| OpenAI chat / Responses / embeddings | Core `api/v1/__init__.py:18-28`; route handlers `chat.py:58`, `responses.py:1837`, `embeddings.py:74`; docs API reference | Uses official OpenAI clients against the explicitly configured `/v1`; retries disabled; no provider URL fallback | Routes source-confirmed; local wire fixtures only; live provider/profile qualification blocked |
| Anthropic Messages | Core `api/v1/__init__.py:24`; `messages.py:955`; docs Anthropic Messages section | Official Anthropic client uses the configured Gateway root, Bearer PAT, and `anthropic-version`; retries disabled | Route source-confirmed; local wire fixture only; live blocked |
| MCP tools list / call | Core `gateway/urls.py:175-207`; `views.py:2662-2875`, `4240-4255`, `5818-5892`; `gateway/mcp.py:690-722`; `tests/unit/gateway/test_mcp_pat_scope_real_auth.py:52-126,241-260` | Runtime scopes checked before upstream contact; unified/per-server JSON-RPC errors may be HTTP 200; SDK uses per-server proxy and never falls back to the upstream server | Source confirmed; local fixture tested; live blocked |
| MCP resources list / read | Core `gateway/urls.py:187-207`; `views.py:2899-3037,5894-6075`; `gateway/mcp.py:690-722` | Separate list/read scopes; server slug is separately configured; returned resources are not treated as executable actions | Source confirmed; local fixture tested; live blocked |
| MCP administrator server list | Core `gateway/urls.py:81-91`; `views.py:1499-1565`; `tests/unit/gateway/test_control_plane_permissions.py:118-132` | Read-only and organization-scoped; `IsAuthenticated` plus `IsAdminUserRole`; SDK requires a distinct administrator client/config and never copies runtime or inference credentials | Source confirmed; local fixture tested; live blocked |
| MCP Streamable HTTP handshake | Core `gateway/urls.py:199-214`; `views.py:4234-4373,5609-5705`; `gateway/mcp_protocol.py:11-34`; `tests/unit/gateway/test_mcp_protocol_versions.py:59-80` | Core currently negotiates 2025-11-25 / earlier supported versions and creates a session; this SDK v0.1 exposes the narrow, allowlisted JSON-RPC facade, not a second full MCP transport implementation | Core source-confirmed; SDK integration blocked/not implemented; live blocked |
| Files, batches, media, completions, videos | Core v1 router and individual route modules | No duplicate client or additional feature claims; users may use upstream native methods, with Core remaining authoritative | Route mounted; SDK feature qualification blocked |
| Decision API, rerank, vector stores | Mounted v1 router contains no dedicated decision/rerank/vector-store route | No methods are advertised | Blocked; ST-1396, ST-1161, ST-1401 remain To Do |

## Authentication discrepancy

`docs/ai-gateway/architecture/MCP_GATEWAY.md` has curl snippets naming `AIDOME_SERVICE_PAT`, while the same document's authentication table says Service, Workload, and Integration PATs are rejected on MCP routes. Current Core `enforce_pat_scope` only exempts a request marked as JWT; a missing PAT context or unidentified credential fails closed (`gateway/mcp.py:690-722`). Real bearer-PAT and JWT tests exercise every MCP entry point (`tests/unit/gateway/test_mcp_pat_scope_real_auth.py`). The SDK therefore accepts only an explicitly provided runtime token and documents that callers must use the credential types accepted by the installed Core; it does not create tokens or infer credentials from the inference client.

## Jira and roadmap status at inspection

- ROADMAP-18 is in Delivery; ST-394 and ST-1162 are To Do. ST-1162 covers a broader release qualification matrix (including Gemini and Realtime); this SDK pack scopes only OpenAI, Anthropic, and MCP convenience clients.
- ROADMAP-24 is in Discovery. Its direction supports reusable endpoint/auth contracts and fixture qualification, not a universal integration claim.
- ST-1394, ST-1395, ST-1396, ST-1401, and ST-1161 are To Do. This repo does not change Core behavior and does not claim embedding governance, decisions, reranking, or vector stores are qualified.

## Local candidate verification

- Python and TypeScript implement the source-confirmed rows above with paired synthetic fixtures. The SDK maps only configured Gateway URLs, encodes nested model IDs as one segment, and rejects dot-segment traversal inputs.
- MCP exposes the allowlisted stateless JSON-RPC calls and read-only server listing. Runtime and administrator credentials use separate configs. Unknown operations, malformed response IDs, malformed resource records, policy errors, and ambiguous POST failures fail closed. The client does not enforce Core tenant or capability policy itself.
- Native inference errors keep upstream exception classes while replacing Gateway error bodies with safe messages; request IDs, bounded retry hints, and safe machine codes are retained. Sync/async cancellation, body-size limits, and stream cleanup have synthetic tests.
- Final `make check` passed locally on CPython 3.12.14 and Node.js 24.19.0: Python 37 passed / 1 live test skipped; TypeScript 16 passed / 1 live test skipped. Ruff, formatting, mypy, Bandit medium/high, detect-secrets, pip-audit, npm audit, wheel/sdist build, Twine checks, npm build/pack, clean installs/imports, package content assertions, and both fixture examples passed. Bandit reported one low B311 item during review: standard non-cryptographic randomness in retry jitter, which is not a security control; CI gates on medium/high findings. The secret scan baseline has no findings; exclusions cover generated SBOM checksums and source revision metadata, and synthetic credential test lines are marked inline.
- The first Python dependency audit found `PYSEC-2026-1845` in pytest 8.4.2. The dev constraint was widened to permit the fixed pytest 9.0.3+ release; the lock now selects a fixed version and the final full Python dependency audit found no known vulnerabilities. The full npm audit initially found `GHSA-g7r4-m6w7-qqqr` in dev-only `tsx@4.21.0` / `esbuild@0.27.7`. I updated the pinned dev tool to `tsx@4.23.16`, which uses `esbuild@0.28.2`; the final full npm audit reports zero vulnerabilities.
- The wheel (17 entries), sdist (27 entries), and npm tarball (24 entries) were checked for package contents. Internal docs, tests, contracts, and scanner baseline are absent; npm types, LICENSE, and NOTICE are present. Clean wheel and tarball imports passed with network connection hooks disabled.
- The live suites were skipped because no authorized Gateway credentials or instance were available. GitHub Actions and the CPython 3.11 / Node 22 matrix were configured but not run remotely in this session. Clean package install used the available package index, so this is not an air-gapped installation proof.
- Python and npm runtime CycloneDX 1.5 SBOMs were generated from locked dependencies. The Python SBOM exporter omits license fields; the separate private license screen records resolved package metadata and remaining human review gates.

## Qualification status

All fixtures are synthetic and local. No licensed Gateway instance, customer data, provider key, or production MCP server was used. `fixture_pass` is not `live_qualified`; package namespace rights, IP review, and release approval remain separate gates.
