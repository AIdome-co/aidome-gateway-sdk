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

**Any tool that reads an OpenAI base URL and API key**:

```sh
export OPENAI_BASE_URL=https://<your-aidome-server>/v1
export OPENAI_API_KEY="$(aidome-token --server https://<your-aidome-server> --format raw)"
```

A token usually lasts about an hour. Run the command again when the tool reports
an expired key. Tools that store a key once and never ask again are
better served by a personal access token.

## Options

| Option | Meaning |
|---|---|
| `--server URL` | Your AIdome server. You can set `AIDOME_SERVER` instead. |
| `--format raw\|json` | `raw` (default): the token alone. `json`: `access_token`, `token_type`, `expires_on` (Unix time). |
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
