# Core synchronization implementation report

## Scope and source

SDK branch: `codex/gateway-sdk-core-sync`, based on merged SDK main `0ccf86ea58846c664ad121ab16c6359470ea6ee5`. Core is read-only at `7d544db37af0330fb2cf2e704f0a858f38a30ae6`. See [coverage evidence](coverage.md) for the before/after matrix and mounted route inventory.

## Implementation

Python and TypeScript model parsing now preserves nested public metadata, optional OpenRouter per-token pricing, and supported-parameter arrays. The `/v1/model/info` helpers return typed allowlisted capabilities and cost fields. Old model envelopes remain valid; missing pricing differs from an explicit zero; provider-qualified IDs remain intact; nested sanitization filters credential and provider configuration keys. Both languages expose typed MCP title, input schema and the four Core-supported annotation hints. Core currently drops output schemas and annotation titles; this is recorded as a server-side gap. Typed rerank and FIM methods use current Core routes; FIM SSE has bounded streaming, cancellation and malformed-event handling. Core does not expose model type or embedding dimensions in its current public metadata allowlist; these are not inferred.

Chat, Responses, embeddings and Anthropic Messages continue to use official provider SDK interfaces. No direct-provider fallback, product dependency, client policy engine, hidden telemetry, or new session-transport dependency is introduced.

## Core-side blockers

Core's current tree mounts `/v1/rerank`, `/v1/fim/completions`, and `/v1/model/info`; these are implemented in the SDK. Core's MCP proxy handles JSON-RPC POST methods and an `initialized` notification, but its view returns fixed protocol `2024-11-05` and does not implement session ID headers, GET SSE, DELETE termination or protocol negotiation. An official Python/TypeScript MCP session transport is not compatible evidence at this source pin. See [ADR-002](adr/ADR-002-mcp-session-boundary.md).

## Verification status

Local `make check` passed on CPython 3.12.14 and Node.js 24.19.0: Python 41 passed / 1 opt-in live test skipped; TypeScript 20 passed / 1 live test skipped. Python Ruff, formatting, mypy, Bandit medium/high, detect-secrets and pip-audit passed; npm lint, strict typecheck and audit passed with zero vulnerabilities. Wheel, sdist and npm tarball built; Twine checks, clean wheel/tarball installation, no-network import smoke checks and both fixture examples passed. Node.js 22.24.0 also passed lint, typecheck, 20 tests (1 live skipped) and build. CPython 3.11.17 passed the full 41-test suite (1 live skipped). No authorized nonproduction Core endpoint was available; live qualification is `BLOCKED`.

Private package inspection: wheel contains 17 entries (runtime, typing marker and license/notice metadata); sdist excludes tests and internal docs; npm tarball contains 24 entries (compiled runtime JS/types, README, license, notice and package manifest), with no fixtures/tests/internal docs. Python and npm CycloneDX BOMs were refreshed to `0.2.0-dev`; dependency versions did not change. Remote GitHub Actions for this branch have not run yet. The previous PR #1 workflow failed, but GitHub job steps were empty and all three log artifacts returned 404 `BlobNotFound`, so its cause remains unknown.

Measured changed-line LOC (added/deleted): production `+935/-51` across 10 files; tests `+191/-2` across 3 files; documentation/contracts `+260/-297` across 20 files; SBOM artifacts `+7/-7` across 2 files; build/lock/CI `+7/-7` across 6 files.

## Release and compatibility

This is the `0.2.0-dev` prerelease candidate. No package is published and no infrastructure is deployed. No cross-repository callers were found in the prior SDK audit; existing public fields and native provider interfaces remain while optional typed fields and methods are added. Python/TypeScript behavior is exercised by shared synthetic fixtures. Remote CI and live Gateway qualification remain unproven.
