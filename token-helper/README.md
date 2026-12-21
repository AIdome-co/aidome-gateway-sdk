# aidome-token

Sign in to the AIdome AI Gateway with your company account, at Microsoft Entra
ID, Google Workspace, Okta or your own Keycloak, and print a token that coding
tools use as their API key.

```sh
aidome-token --server https://<your-aidome-server> --format raw
```

- **stdout** carries the token and nothing else. Sign-in prompts and errors go
  to stderr.
- The first run shows a device code: open the link, enter the code and sign
  in. Later runs reuse or refresh the sign-in silently until your session ends.
- Personal access tokens keep working; this is an alternative for
  organizations that sign in with their own identity provider.

| Identity provider | Signs in through | Sends the gateway |
|---|---|---|
| Microsoft Entra ID | MSAL, device code | access token |
| Google Workspace | OAuth 2.0 device code | ID token (Google's access tokens are opaque) |
| Okta (custom authorization server) | OAuth 2.0 device code | access token |
| Keycloak | OAuth 2.0 device code | access token |

## Install

Requires Python 3.11 or later. The package is not published yet; from a
checkout of this repository:

```sh
pipx install ./token-helper
```

This is a separate package from `aidome-gateway-sdk`. The SDK never signs in or
caches tokens; this helper does both, so it ships on its own.

## Use it with a coding tool

**OpenCode** finds the helper by itself:

```sh
opencode auth login https://<your-aidome-server>
```

**Codex, Goose and Hermes** run the helper themselves and renew the token on
their own; see [Tools that run the helper for you](#tools-that-run-the-helper-for-you).

**Any tool that reads an OpenAI base URL and API key**:

```sh
export OPENAI_BASE_URL=https://<your-aidome-server>/v1
export OPENAI_API_KEY="$(aidome-token --server https://<your-aidome-server> --format raw)"
```

## When the token expires

The token the helper prints lasts about an hour; your identity provider decides
exactly how long. Nothing renews a token a tool already holds. What renews it is
running `aidome-token` again, and that is cheap:

| You run `aidome-token` | What it does | You see |
|---|---|---|
| The first time | Device-code sign-in | A code to enter in the browser |
| While the cached token is still valid | Prints the cached token, without calling the identity provider | Nothing |
| After the token expired | Gets a new one with the cached refresh token | Nothing |
| After your session ended (signed out, password changed, the admin revoked it, or it reached the limit your admin set) | Device-code sign-in again | A code to enter in the browser |

So whether you have to do anything depends on how the tool gets its key:

| How the tool gets its key | Renewal | What you do |
|---|---|---|
| Runs a command for each request, such as the AIdome SDKs' `token_provider` (below) | ✅ Automatic | Nothing, until your session ends |
| Runs a command on a timer and after a rejected key, such as Codex, Goose and Hermes ([set up below](#tools-that-run-the-helper-for-you)) | ✅ Automatic | Nothing, until your session ends |
| Runs the command once at sign-in and saves the result, such as OpenCode's `opencode auth login` | Manual | Run `opencode auth login https://<your-aidome-server>` again when OpenCode reports an expired key. It finishes without a browser while your session lasts. |
| Reads an environment variable you set, such as `OPENAI_API_KEY` | Manual | Set the variable again with `$(aidome-token …)` and restart the tool. Also silent while your session lasts. |

A tool that stores a key once and never asks again, for an unattended job or a
long-running service, is better served by a personal access token.

### Tools that run the helper for you

These tools run `aidome-token` in the background and give it only a few seconds
to answer, too short to enter a device code. **Run it once in a terminal first**
so a sign-in is cached:

```sh
aidome-token --server https://<your-aidome-server> --format raw > /dev/null
```

After that each background run prints the cached or refreshed token at once.
When your session ends the background run fails; run the line above again.
Replace `<model-id>` with a model your AIdome admin enabled.

**Codex** (`~/.codex/config.toml`). Codex re-runs the command every 5 minutes
and after the gateway rejects the token:

```toml
model_provider = "aidome"
model = "<model-id>"

[model_providers.aidome]
name = "AIdome"
base_url = "https://<your-aidome-server>/v1"
wire_api = "responses"

[model_providers.aidome.auth]
command = "aidome-token"
args = ["--server", "https://<your-aidome-server>", "--format", "raw"]
```

**Goose** (`~/.config/goose/custom_providers/aidome.json`; on Windows
`%APPDATA%\Block\goose\config\custom_providers\aidome.json`). Goose re-runs
the command every `refresh_interval` seconds and after the gateway rejects the
token. Its default is an hour, as long as the token lasts, so set 300:

```json
{
  "name": "aidome",
  "engine": "openai",
  "display_name": "AIdome",
  "base_url": "https://<your-aidome-server>/v1/chat/completions",
  "models": [{ "name": "<model-id>", "context_limit": 128000 }],
  "requires_auth": true,
  "auth": {
    "command": "aidome-token",
    "args": ["--server", "https://<your-aidome-server>", "--format", "raw"],
    "refresh_interval": 300
  }
}
```

**Hermes** (`~/.hermes/config.yaml`). Hermes reads `expires_in` from the JSON
output and keeps the token until shortly before it expires:

```yaml
providers:
  aidome:
    base_url: "https://<your-aidome-server>/v1"
    api_mode: chat_completions
    model: <model-id>
    key_cmd: "aidome-token --server https://<your-aidome-server> --format json"
```

## Options

| Option | Meaning |
|---|---|
| `--server URL` | Your AIdome server. You can set `AIDOME_SERVER` instead. |
| `--format raw\|json` | `raw` (default): the token alone. `json`: `access_token`, `token_type`, `expires_on` (Unix time), `expires_in` (seconds left) and `expires_at` (ISO 8601, UTC). |
| `--issuer URL` | Which issuer to use when the server offers several. |
| `--client-id ID` | The application (client) ID to sign in as, when the server does not name one. |
| `--username UPN` | Entra ID only: which cached account to use when you have several. |
| `--logout` | Forget the cached sign-in for that issuer and client. |

Google sign-in also needs the client secret of the Google OAuth client, which
the server never publishes. Your AIdome admin gives it to you; set it in
`AIDOME_TOKEN_CLIENT_SECRET`.

## What it trusts

- The issuer, the app to sign in as and the scopes come from the server's
  public discovery document, `https://<your-aidome-server>/.well-known/aidome-client.json`:
  `gateway_auth.entra` for Entra ID, `gateway_auth.oidc` for the others
  (`provider`, `issuer`, `client_id`, optional `scopes`).
- Entra ID: it signs in only at a Microsoft Entra sign-in host, with a tenant
  ID (never `common` or `organizations`).
- Google: only at `https://accounts.google.com`. Okta: only at a custom
  authorization server (`/oauth2/<id>`), never the org authorization server,
  whose tokens only Okta can validate. Keycloak: only at a realm
  (`/realms/<name>`).
- For Google, Okta and Keycloak it reads the endpoints from the issuer's own
  `/.well-known/openid-configuration`, refuses one that names another issuer,
  and uses only `https` endpoints.
- It refuses a plain `http` AIdome server except for `localhost`.

## Token cache

The sign-in is cached in the OS keyring: Keychain on macOS, DPAPI on Windows,
libsecret on Linux. Entra ID sign-ins are kept by MSAL; Google, Okta and
Keycloak sign-ins are kept per issuer and client in a second encrypted file. Where no keyring is available, as on most headless
Linux machines, it is cached in a file that only you can read, and the helper
says where:

- Linux and macOS: `$XDG_CACHE_HOME/aidome-token/` (default `~/.cache/aidome-token/`)
- Windows: `%LOCALAPPDATA%\aidome-token\`

## For the AIdome admin

The server offers a sign-in once a trusted issuer for that identity provider is
active and listed in the discovery document.

### Microsoft Entra ID

The app registration the helper signs in as needs:

- **Expose an API**, with its application ID as the issuer's audience.
- **Allow public client flows** set to *Yes* (Authentication blade), for the
  device code sign-in.
- `api.requestedAccessTokenVersion` set to `2` in the app manifest, so Entra
  issues tokens whose issuer is `https://login.microsoftonline.com/<tenant>/v2.0`.
- If the trusted issuer pins the authorized party (`azp`), that app's ID is
  the one the helper signs in as. Otherwise the audience is used, when it is an
  application ID.

### Google Workspace

- In the Google Cloud console, create an OAuth client of type **TVs and
  Limited Input devices**. Google allows only the `openid`, `email` and
  `profile` scopes for it, which is what the helper asks for.
- Trusted issuer: issuer `https://accounts.google.com`, audience the client ID
  (Google ID tokens carry it as `aud`).
- Give developers the client secret for `AIDOME_TOKEN_CLIENT_SECRET`. Google
  requires it to finish a device sign-in and to refresh one.

### Okta

- Create an OIDC **Native** app with the **Device Authorization** grant type.
- Use a custom authorization server (for example `default`), and allow the
  Device Authorization grant in its access policy rule.
- Trusted issuer: `https://<your-okta-domain>/oauth2/<server-id>`, audience the
  authorization server's audience. The helper asks for `openid profile
  offline_access`, so Okta returns a refresh token.

### Keycloak

- Create a public OpenID Connect client and turn on **OAuth 2.0 Device
  Authorization Grant** in its capability config.
- Trusted issuer: `https://<your-keycloak>/realms/<realm>`. Add an audience
  mapper to the client so its access tokens carry the audience the trusted
  issuer expects.
- To request more scopes than `openid`, list them in the discovery entry's
  `scopes`.

## Use it from the Python SDK

The SDK calls `token_provider` for every request, so each request runs
`aidome-token`, which returns the cached token or renews it. The token never
expires under a running program; only the end of your session needs you.

```python
import subprocess

from aidome_gateway import GatewayConfig

server = "https://<your-aidome-server>"
gateway = GatewayConfig(
    base_url=f"{server}/v1",
    token_provider=lambda: (
        subprocess.run(
            ["aidome-token", "--server", server, "--format", "raw"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    ),
)
```

## Development

From the repository root, `make package-token-helper` runs Ruff, mypy, Bandit,
pip-audit, the tests, the build and a wheel smoke test. The tests also read the
shared discovery fixtures in `contracts/fixtures/client-discovery-entra.json`
and `contracts/fixtures/client-discovery-oidc.json`.
