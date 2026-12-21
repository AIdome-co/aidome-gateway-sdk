# Authentication and endpoint configuration

Each client requires an explicit base URL and token provider. Gateway inference URLs end in exactly one `/v1`. MCP URLs point to the Core base and preserve any deployment prefix. The SDK does not derive one endpoint from another, store secrets, mint tokens, select a weaker credential, or fall back to a public provider URL.

Use HTTPS for installed environments. Plain HTTP is accepted only when `allow_insecure_loopback` / `allowInsecureLoopback` is explicitly enabled for a loopback fixture. URL user info, query strings, fragments, and traversal segments are rejected. Redirects are not followed; authorization and cookies are not sent to another origin. Python accepts an `ssl.SSLContext` for private trust roots. Node callers can inject a fetch implementation configured with their private CA; default Node fetch uses the system trust store.

For sign-in with Microsoft Entra ID, Google Workspace, Okta or Keycloak, the separate [`aidome-token`](../token-helper/README.md) command signs the developer in and prints a Gateway token; pass a `token_provider` that runs it. The SDK calls the provider for every request, and the helper returns its cached token or renews it with the refresh token, so tokens are renewed without the caller doing anything until the identity provider ends the session ([When the token expires](../token-helper/README.md#when-the-token-expires)). The SDK package itself still never signs in or caches tokens.

Keep credentials separate by role:

| Client | Base | Credential |
|---|---|---|
| OpenAI / Anthropic inference | AI Gateway URL ending `/v1` | Explicit inference token provider |
| MCP runtime | Core URL, optionally with a deployment prefix | Credential accepted by the installed Core and operation scopes |
| MCP administrator | Core URL, optionally with a deployment prefix | Separate administrator credential; read-only server list in this SDK |

Core source and real-auth tests reject Service, Workload, and Integration PATs on MCP routes. Use a Human PAT or a verified Keycloak JWT as supported by the installed deployment. A documentation example elsewhere names a Service PAT, but current scope code and tests take precedence. A client cannot locally prove a token's identity or scopes; Core remains authoritative and denial stays an error.

Every factory re-resolves the credential from its token provider on each request: the bounded transports (Python) and the gateway fetch wrapper (Node.js) set the Authorization header from the provider at dispatch time. Long-lived clients therefore pick up rotated tokens; the initial value passed to a native constructor is only a bootstrap snapshot.
