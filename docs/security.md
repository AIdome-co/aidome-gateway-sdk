# Security and distribution notes

- Explicit HTTPS endpoint and separate per-role token providers; no token minting, fallback, or hidden telemetry.
- Redirects are rejected. Cookie and proxy-authorization headers are stripped from Node requests. The SDK's configured bearer token is sent only to the configured origin.
- Direct JSON and MCP responses are size bounded; URLs reject traversal and credentials; GET retry is opt-in and POST is never replayed.
- Errors redact response bodies and never include credential callback failures. Native OpenAI / Anthropic exception classes are retained, with safe status, request ID, retry delay, and machine code; Gateway response prose is replaced before those clients parse it.
- SDK authorization is not a policy engine. Core evaluates identity, tenant, scopes, MCP visibility, policy, and audit.
- Nested model metadata is bounded and recursively filtered for credential-like fields and internal provider configuration. MCP annotations are untrusted display hints and never drive authorization.
- No browser support is advertised. Do not bundle server credentials into browser applications.
- `make check` scans Python source with Bandit (medium/high findings fail), tracked files with detect-secrets, and locked Python/npm dependencies with pip-audit/npm audit. The retry jitter uses non-cryptographic randomness by design; it is not an authentication or policy control. The secret scan excludes generated SBOM files and source-revision/checksum metadata; synthetic credential examples carry inline allowlist comments. A low-severity esbuild advisory in dev-only `tsx` was fixed by updating to `tsx@4.23.16` / `esbuild@0.28.2`; the final npm audit reports zero vulnerabilities.

The only bundled code license is the unmodified Apache-2.0 text. The Python and npm packages include only their runtime code, package README, license, and notice; private evidence, tests, fixtures, and internal docs are not packaged. Package names and rights, IP review, dependency license review, security approval, and publication remain pending. This local candidate is not a release approval or Gateway entitlement.
