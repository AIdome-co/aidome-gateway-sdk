# OSS survey: how clients sign in to an AI gateway with enterprise SSO

How other open-source tools sign a user in to an AI gateway, read from their
code rather than their READMEs. Use it to compare a change to `token-helper/`
against what those tools do, and add to it when you read a new one.

26 repositories, shallow clones, December 2026. Commit SHAs at the end; file
paths are relative to each repository. Section 4 compares `aidome-token` as it
was before the JSON expiry fields and the Codex, Goose and Hermes setup were
added.

✅ = verified in code. 🔶 = inferred (not traced to the end).

## 1. Agent harnesses: how they get a gateway credential

| Tool | Static key | Runs a command for the key | Command output it reads | When it re-runs the command | Built-in OAuth to a gateway | Evidence |
|---|---|---|---|---|---|---|
| Codex CLI | ✅ | ✅ `[model_providers.X.auth] command` | raw token | every `refresh_interval_ms` (default **300 000 = 5 min**) and after a 401 | ✅ `gateway_oauth`: auth code + PKCE on a loopback port, optional device code, endpoints discovered from the gateway (RFC 8414 / 9728), keyring store, refresh 30 s ahead | `protocol/src/config_types.rs:578-615`, `model-provider-info/src/gateway_oauth.rs`, `login/src/oauth_session.rs:49`, `cloud-config/src/discovery.rs` |
| Codex CLI (2nd form) | | ✅ `gateway_oauth.credential_export` | raw token | cached until a 401 | | `model-provider/src/gateway_export.rs`, `gateway_auth.rs:63` |
| Goose | ✅ | ✅ declarative provider `auth` command | raw token | every `refresh_interval` (examples: 3600 s), and after an auth failure; `0` = only after a failure ("matching Codex") | Databricks only: auth code + PKCE loopback, `/oidc/.well-known/oauth-authorization-server` | `crates/goose/src/providers/command_auth.rs:20-170`, `providers/oauth.rs` |
| Hermes | ✅ | ✅ `key_cmd` ("the apiKeyHelper / gcloud print-access-token idiom") | raw token **or JSON** `access_token` + `expires_in` / `expiry` / `expiresOn` | per request, cached until 60 s before expiry; 15 min when no expiry | Entra ID via `azure-identity` `DefaultAzureCredential` (env SP → workload identity → MSI → VS Code → Azure CLI → …), token provider called per request | `agent/command_token_source.py:1-33,85-110`, `agent/azure_identity_adapter.py` |
| OpenCode | ✅ | ✅ well-known `auth.command` (used by AIdome today) | raw token | **never**: run once at `opencode auth login`, saved as a key | | `packages/core/src/integration.ts:722-780`, `wellknown/plugin.ts` |
| OpenCode (identities) | | ✅ `identity` type `command` | raw token or JSON `token` + `expires_at` (ISO or Unix) | until `expires_at`, or **5 min** without one | ✅ `identity` type OIDC: issuer discovery, auth code + PKCE on 127.0.0.1 loopback, refresh 30 s ahead, `token: "id"` sends the ID token | `packages/core/src/identity.ts:28-30,300-365`, `identity/oidc.ts:25-255` |
| Cline | ✅ | | | | Azure OpenAI `azure.useIdentity` flag 🔶 (implementation not traced) | `sdk/packages/llms/src/providers/compat.ts:524` |
| Gemini CLI | ✅ | | | | Google sign-in for Google's API and MCP OAuth only; nothing for a third-party gateway | `packages/core/src/code_assist/oauth2.ts`, `mcp/oauth-provider.ts` |
| Continue | ✅ | | | | none found | grep: no matches outside lockfiles |
| OpenHands | ✅ | | | | device flow to its own cloud only | `src/api/device-flow-client.ts` |
| OpenClaw / NemoClaw | ✅ | | | | vendor OAuth plugins (OpenRouter, …); nothing for an enterprise IdP | `extensions/openrouter/oauth.ts` |

**Pattern:** 4 of the 5 harnesses that run a command re-run it on their own (Codex, Goose, Hermes, OpenCode identities). Only OpenCode's well-known login, the path AIdome uses today, runs it once.

## 2. Dedicated sign-in CLIs (the "token helper" pattern itself)

| CLI | Default grant | Other grants | Token cache | How the caller renews | Evidence |
|---|---|---|---|---|---|
| Azure/kubelogin (Entra) | **device code** | interactive browser, `azurecli` (reuse `az login`), azd, MSI, workload identity, SP, ROPC | MSAL persistent cache + auth record | kubectl re-runs it when `expirationTimestamp` passes (ExecCredential) | `pkg/internal/token/options.go:91`, `execCredentialPlugin.go` |
| int128/kubelogin (any OIDC) | **auth code + loopback** (`auto`) | device code, authcode-keyboard, password, client credentials | keyring (`go-keyring`) or disk | same (ExecCredential); refreshes the **ID token** with the refresh token | `pkg/cmd/authentication.go:32-76`, `pkg/tokencache/repository/repository.go:17-45` |
| GitHub `gh` | device flow when the host supports it, else web | | OS keyring; plain text only with `--insecure-storage` | `gh auth token` prints it; refreshable tokens | `internal/authflow/flow.go:66-145`, `pkg/cmd/auth/login/login.go:209` |
| AWS CLI v2 SSO | **auth code + PKCE in the browser** | `--use-device-code`, `--no-browser` | `~/.aws/sso/cache` | `credential_process` / SDK refresh | `awscli/customizations/sso/utils.py:64-73` |
| Pomerium CLI | browser to the proxy's own login | | local JWT cache | ExecCredential / tunnel | `authclient/authclient.go` |

## 3. Chat apps and gateways: what they accept on their API

| Product | Web SSO (Entra etc.) | Accepts the IdP's JWT as an API bearer | CLI sign-in | Evidence |
|---|---|---|---|---|
| LiteLLM | ✅ | ✅ `enable_jwt_auth` | ✅ browser SSO, then the proxy **mints its own key** (`/sso/cli/start`, `/sso/cli/poll`), plus a PKCE login | `proxy/auth/user_api_key_auth.py:2934,4254`, `proxy/client/cli/commands/auth.py:706-1156` |
| Agentgateway | n/a | ✅ JWT policy (JWKS, issuer, audiences), RFC 9728 for MCP | | `src/http/jwt.rs`, `src/mcp/auth.rs` |
| LibreChat | ✅ OpenID (Entra) | ✅ `OPENID_REUSE_TOKENS` validates the IdP token | | `api/strategies/openIdJwtStrategy.js:109-180`, `server/middleware/requireJwtAuth.js:42-54` |
| Open WebUI | ✅ (Microsoft tenant, generic OAuth) | ❌ its own session JWT or `sk-` API key | | `utils/auth.py:405-580`, `config.py:2793` |
| Onyx | ✅ OIDC / SAML / Google | 🔶 has `auth/jwt.py` (not traced) | | `backend/onyx/auth/jwt.py` |
| LobeChat | ✅ 17 providers incl. Microsoft, Okta, Keycloak, Google, generic OIDC | ❌ | | `src/libs/better-auth/sso/providers/` |
| Jan | | | ✅ device-style browser approval with PKCE, then a service key (Tokamak) | `src-tauri/src/core/cli/device_auth.rs:1-20` |
| Chatbox, big-AGI | | | vendor OAuth only (Copilot, Qwen device; OpenRouter PKCE) | `src/main/oauth/providers/`, `openrouter.oauth.ts` |
| AnythingLLM, Rocket.Chat | ✅ (app login) | ❌ | | no gateway-token path found |

## 4. aidome-token against the pattern

| | Industry | aidome-token today | Verdict |
|---|---|---|---|
| Separate helper that prints a token | Azure/kubelogin, int128/kubelogin, `gh auth token`, `gcloud print-access-token` | ✅ | aligned |
| Grant | Interactive desktop default is **auth code + PKCE loopback** (int128 kubelogin, AWS CLI, OpenCode OIDC, Codex gateway OAuth). Device code is the default only in Azure/kubelogin and gh, and an option elsewhere | device code only | ⚠️ gap: Entra tenants commonly block device code with Conditional Access, and it can't use the user's existing browser session |
| Cache | OS keyring, refresh token, renew 30-60 s ahead | ✅ msal-extensions / encrypted file, 60 s | aligned. Note: gh falls back to plain text only when asked; we fall back on our own, with a warning |
| ID token for IdPs with opaque access tokens | int128 kubelogin and OpenCode `token: "id"` send the ID token | ✅ Google only | aligned |
| JSON output read by other tools | Hermes: `access_token` + `expires_in` / `expiry` / `expiresOn`. OpenCode: `token` + `expires_at`. kubectl: ExecCredential `expirationTimestamp` | `access_token`, `token_type`, `expires_on` (Unix) | ⚠️ no tool reads `expires_on`, so they fall back to their own TTL (Hermes 15 min, OpenCode 5 min). Now also prints `expires_in`, `expires_at` and `token` |
| Automatic renewal in coding tools | Codex `auth.command`, Goose `auth`, Hermes `key_cmd`, OpenCode command identity all re-run the helper | README covers OpenCode well-known (manual), env vars (manual) and the SDK | ⚠️ docs gap: Codex, Goose and Hermes renew on their own today, with config we don't document. Now in the token-helper README |
| Reuse an existing Azure login | Azure/kubelogin `azurecli`, Hermes `DefaultAzureCredential` | ❌ | optional, later |
| Gateway mints its own key after SSO | LiteLLM CLI, Jan/Tokamak | ❌ (PATs are created in the UI) | alternative design, not needed while the gateway accepts IdP JWTs |
| Gateway accepts the IdP JWT | LiteLLM, Agentgateway, LibreChat | ✅ trusted issuers, RFC 9728 | aligned |

## Commits read

agentgateway a097970 · anythingllm dd83c58 · aws-cli 71100ac · azure-kubelogin 8f27d30 · big-AGI 0458ba3 · chatbox 4d524f2 · cline 9989d14 · codex bbbd405 · continue 5522c6f · gemini-cli 84cf74b · gh c74e78b · goose d7dcf76 · hermes-agent 5ed9f859 · int128-kubelogin 1697550 · jan 49a84bd · librechat f445c04 · litellm 8ef5ff99 · lobe-chat 3e12dc42 · nemoclaw 352ef38 · onyx 7c278ac · open-webui 8f8ff29 · openclaw da3dab2e2 · opencode d7f32982 · openhands eac4f8f · pomerium-cli 2999c89 · rocket.chat 10a1f0b4
