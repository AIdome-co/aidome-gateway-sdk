# Gateway SDK implementation handoff

## Decision

**PASS LOCAL CANDIDATE / BLOCKED INTEGRATION / NO-GO FOR RELEASE.** Both package candidates build, pass their local fixture suites, and install from clean artifacts. A licensed Gateway qualification run, remote CI execution, IP and security approval, and package namespace approval remain open release gates.

## Repository and source boundary

- Repository: `AIdome-co/aidome-gateway-sdk`; branch: `codex/gateway-sdk-v0.1`.
- Base commit: `1d754d3a9f145d4e3725353180a90ad89f3d8a2e` (repository contained only `LICENSE`). Implementation commit before this report: `1848417`.
- Read-only Core source pin: `33c07b90d71bae820bfbde11b7523797e06d490f`. Read-only docs source pin: `88b4bbd9b0d2e304338d4709508a3c55fb6d66e4`.
- No SDK callers were found in the checked-out Core, client-suite, Exposure, Edge, docs, infrastructure, or cloud repositories. No sibling repository was changed.
- Source PRs #3122 and #3204 remain open; this implementation does not depend on them. Jira and roadmap status were read only: ROADMAP-18 is in Delivery; ST-394 and ST-1162 are To Do; ROADMAP-24 is in Discovery; ST-1394, ST-1395, ST-1396, ST-1401, and ST-1161 are To Do. No Jira updates were made.
- The deliverable is two SDK packages. It does not change Gateway services, `aidome.sh`, install/upgrade behavior, or tenant policy. No push, package publication, deployment, or PR creation occurred.

## Scoped work and evidence

| Pack task | Result | Evidence and boundary |
|---|---|---|
| R1 source and scope | Pass | Core and docs pins above; existing callers checked; routes and credential behavior recorded in `docs/internal/coverage.md`. |
| D1 contracts | Pass | Package APIs, supported routes, errors, compatibility, and security limits are described in the READMEs and `docs/`; paired fixtures and `contracts/profile-matrix.yaml` distinguish source, fixture, and live status. |
| I1 Python SDK | Pass | Typed sync/async client, bounded HTTPX transport, model metadata, official OpenAI/Anthropic clients, error mapping, MCP client, package metadata, and `py.typed`. |
| I2 TypeScript SDK | Pass | Strict ESM client, fetch/AbortSignal transport, runtime response validation, official OpenAI/Anthropic clients, MCP client, export declarations, and Node 22 minimum. |
| I3 MCP | Pass for scoped facade | Allowlisted stateless JSON-RPC tool/resource calls and a separate read-only admin server list are implemented. Full Streamable HTTP initialize/version/session transport is out of scope and is not claimed as implemented. |
| T1 fixture parity | Pass for local contract | Paired synthetic fixtures cover model, inference, MCP, denial, malformed response, retry, cancellation, and credential isolation behavior. Live provider/profile parity remains blocked. |
| S1 security and licenses | Pass for local review | Bandit, detect-secrets, pip-audit, npm audit, package-content inspection, runtime SBOMs, and package license metadata screen completed. Human legal/IP and security approval remain open. |
| O1 CI and packaging | Pass locally; remote CI unverified | Pinned GitHub Actions workflow and local `make check` cover both builds, checks, tarball/wheel inspection, clean installation, and import without network connections. GitHub-hosted jobs were not run. |
| L1 examples and handoff | Pass | Python and TypeScript fixture examples ran; quickstarts and this internal handoff are included. |

```text
Base: LICENSE only
  ↓
Candidate: Python SDK + TypeScript SDK + paired contracts/tests
           + CI + package metadata + docs/examples + SBOMs
```

The scoped clients expose model list/retrieve, OpenAI chat/Responses/embeddings, Anthropic Messages, and the listed MCP facade. They do not add decision, rerank, vector-store, file, batch, media, completion, video, or realtime convenience APIs. Unknown model IDs do not fall back to a provider.

## Diff size

The final implementation tree adds 75 files and 13,134 lines before counting this handoff report, with no deletions. The report is the 76th changed file. The measured additions are:

| Area | Added lines |
|---|---:|
| Python and TypeScript production source | 2,794 |
| Unit and opt-in live tests | 1,527 |
| Docs, READMEs, and examples | 492 |
| Contracts and fixtures | 198 |
| CI and package configuration, excluding lockfiles | 295 |
| Lockfiles | 3,865 |
| CycloneDX SBOMs | 3,413 |
| Secret-scan baseline | 139 |
| License and notice copies | 411 |
| **Total** | **13,151** |

## Local verification

Final command: `UV_CACHE_DIR=/workspace/work/uv-cache PIP_CACHE_DIR=/workspace/work/pip-cache NPM_CONFIG_CACHE=/workspace/work/npm-cache make check`.

- Environment: CPython 3.12.14 and Node.js 24.19.0. The checked-in CI matrix targets CPython 3.11/3.12 and Node.js 22.
- Python: Ruff check and format passed; mypy passed; Bandit medium/high scan passed; detect-secrets hook passed; pip-audit reported no known vulnerabilities; pytest reported **37 passed, 1 skipped**. The skipped test is the opt-in live Gateway smoke test.
- TypeScript: ESLint and typecheck passed; `npm audit --audit-level=high` passed; Node test runner reported **16 passed, 1 skipped**. The skipped test is the opt-in live model-list test.
- Packaging: Python sdist and wheel built; Twine checks passed; clean wheel install and `pip check` passed. npm build, `npm pack`, clean tarball install, and ESM import passed. Import smoke checks disabled socket connection methods and observed no import-time network attempt.
- Content inspection: Python wheel (17 entries), Python sdist (27 entries), and npm tarball (24 entries) contain no internal docs, tests, contracts, or secret baseline. npm declarations, LICENSE, and NOTICE are present.
- Both fixture examples ran without provider keys. They use only synthetic responses.
- One early `make check` stopped on Ruff E501 for an overlong inline test annotation. The annotation was shortened. The final complete check passed with no pytest deprecation warning.
- No line or branch coverage percentage was collected; this report makes no 100% coverage claim.

### Dependency and static-scan findings

- The first Python audit found `PYSEC-2026-1845` in pytest 8.4.2. The dev constraint was widened to accept the fixed release line, and the final lock selects pytest 9.2.0. The final strict audit of the exported all-extras and dev dependency set found no known vulnerabilities.
- The full npm lockfile audit first reported `GHSA-g7r4-m6w7-qqqr` in dev-only `tsx@4.21.0` / `esbuild@0.27.7`. This was a valid dependency finding. Rechecking the registry showed `tsx@4.23.16` uses fixed `esbuild@0.28.2`; the lockfile was updated. The final full npm audit reports zero vulnerabilities.
- Bandit initially reported B311 at `random.uniform` in retry backoff. This is a **false positive for the security use case**: the value only jitters bounded retry delays and is not a credential, authorization decision, or cryptographic secret. The CI gate fails on medium/high findings; the low finding remains documented.
- The detect-secrets baseline contains no findings. The scan excludes generated SBOM checksum files and metadata lines containing source revisions/checksums. Two synthetic credential-shaped test lines have inline allowlist markers. These exclusions and fixtures are documented in `docs/security.md`.

## Security behavior matrix

| Area | Implemented behavior and local proof | Remaining limit |
|---|---|---|
| Authentication and origin | Explicit configured origin and token provider; HTTPS by default; URL credentials/fragments rejected; cleartext limited to explicit loopback. Native clients use only the configured Gateway URL. | No live PAT/JWT validation against a licensed instance. |
| Tenant and scope | Configs are per client and role; tests cover concurrent clients without credential bleed. MCP denials are returned as errors. | Core remains authoritative for tenant, role, PAT scope, server visibility, and policy. SDK tests do not prove cross-tenant isolation in a running Core. |
| Secret and error leakage | Token callback failures and Gateway error bodies are redacted, including official OpenAI/Anthropic exception text, `repr`, and captured logs. Request IDs/status/safe codes are retained. | Scanner excludes generated checksum/source-reference metadata described above. |
| Retry and ambiguous writes | Bounded retries are opt-in for GET; 401/403 and policy errors are not retried; POST is never automatically replayed. A post-dispatch timeout is indeterminate. | Retry and timeout behavior is fixture tested, not qualified against a live intermediary. |
| Redirects and response validation | Redirects rejected; same-origin handling; body size/content type/JSON shape/JSON-RPC IDs validated; path traversal and unsupported methods rejected. | Tests use synthetic transports, not a deployed reverse proxy. |
| Outage and cancellation | Safe typed transport errors, timeout and cancellation cleanup, bounded stream/body reads, and no direct upstream fallback are tested. | No Gateway outage drill or real provider stream was run. |
| Packaging and licensing | Runtime SBOMs and dependency metadata review included; packages carry Apache-2.0 LICENSE and NOTICE; private evidence/tests/fixtures are excluded. | Python runtime has MPL-2.0 dependency; npm runtime has Unlicense dependency. Human attribution, IP, trademark, namespace, and final distribution review are required. |
| Offline and telemetry | Import-time network smoke passed; no telemetry or licensing-service dependency is implemented. | Package installation used the available package index. This is not proof of an air-gapped install or offline dependency acquisition. |

## Artifacts and dependency inventory

Local, ignored build outputs from the final successful `make check`:

| Artifact | Version | SHA-256 |
|---|---|---|
| `python/dist/aidome_gateway_sdk-0.1.0.dev0-py3-none-any.whl` | `0.1.0.dev0` | SHA-256: `70f02421b6b3f4c5e2451a9d7333237dd7b40b35f8c58dd81c06648efd3b5ce8` |
| `python/dist/aidome_gateway_sdk-0.1.0.dev0.tar.gz` | `0.1.0.dev0` | SHA-256: `22f7983eef5cfad9f1a8c2de70df2c61c8be463b545ceafd70967b040ca123c5` |
| `typescript/aidome-gateway-sdk-0.1.0-dev.0.tgz` | `0.1.0-dev.0` | SHA-256: `5fc194db1b55a7896a3fa5fc596d61dc2779047f81d39170683ec6254c1ad018` |

Python and npm CycloneDX 1.5 SBOMs were generated from the lockfiles. The runtime graphs include 21 Python components and 9 Node components. Python's exporter omits license declarations; `docs/internal/dependency-license-review.md` records resolved metadata. Development dependencies are excluded from runtime SBOMs and product package installs.

Reproduction commands are in `Makefile` and `sbom/README.md`. The repository and npm package are marked private/local candidates; no package was published.

## Open qualification and ownership

- **Gateway integration owner — Platform/Core:** run the opt-in live suite against a licensed, approved nonproduction Gateway. Record Core build, tenant/auth context, exact accessible model IDs, synthetic chat/Responses/embeddings, Anthropic Messages, denial behavior, and read-only MCP checks. No instance or credentials were available here.
- **Protocol owner — Platform/Core:** if full MCP Streamable HTTP support is required, pin the installed Core protocol contract and implement/qualify initialize, version negotiation, and session lifecycle as a separate scoped change.
- **Release owners — CTO, legal/IP, and security:** clear package namespace rights, code/license obligations, third-party attributions, security review, and publication approval.
- **CI owner — repository maintainer:** run the checked-in GitHub Actions workflow after the branch is connected to the intended remote. The remote CPython 3.11/3.12 and Node 22 jobs have not been observed in this work.
- No external Core, Exposure, Edge, or Jira changes are proposed by this scoped deliverable. Broader route/profile parity and the To Do roadmap items remain separate work.
- Costs were not metered. No customer data, licensed Gateway, provider key, or production MCP server was used; no provider charges were incurred by these fixture runs.

## Readiness statement

The local code, tests, docs, SBOMs, package builds, and CI definitions are complete for the scoped SDK candidate. Live integration, full MCP session transport, remote CI results, air-gapped dependency installation, legal/IP review, and human security approval are unproven or explicitly out of scope. Keep the repository and packages private until those gates are closed.
