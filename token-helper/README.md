# aidome-token

Sign in to the AIdome AI Gateway with your own Microsoft Entra ID account and
print an access token that coding tools use as their API key.

```sh
aidome-token --server https://<your-aidome-server> --format raw
```

- **stdout** carries the token and nothing else. Sign-in prompts and errors go
  to stderr.
- The first run shows a device code: open the link, enter the code and sign
  in. Later runs refresh silently until your Entra session ends.
- Personal access tokens keep working; this is an alternative for
  organizations that sign in with Entra ID.

## Install

Requires Python 3.10 or later. The package is not published yet; from a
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

An Entra access token lasts about an hour. Run the command again when the tool
reports an expired key. Tools that store a key once and never ask again are
better served by a personal access token.

## Options

| Option | Meaning |
|---|---|
| `--server URL` | Your AIdome server. You can set `AIDOME_SERVER` instead. |
| `--format raw\|json` | `raw` (default): the token alone. `json`: `access_token`, `token_type`, `expires_on` (Unix time). |
| `--issuer URL` | Which Entra tenant to use when the server offers several. |
| `--client-id ID` | The application (client) ID to sign in as, when the server does not name one. |
| `--username UPN` | Which cached account to use when you have several. |
| `--logout` | Forget the cached sign-in for this server's tenant. |

## What it trusts

- The tenant, the app to sign in as and the scope come from the server's
  public discovery document, `https://<your-aidome-server>/.well-known/aidome-client.json`.
- It signs in only at a Microsoft Entra sign-in host, with a tenant ID
  (never `common` or `organizations`), and refuses plain `http` except for
  `localhost`.

## Token cache

The sign-in is cached by MSAL in the OS keyring: Keychain on macOS, DPAPI on
Windows, libsecret on Linux. Where no keyring is available, as on most headless
Linux machines, it is cached in a file that only you can read, and the helper
says where:

- Linux and macOS: `$XDG_CACHE_HOME/aidome-token/` (default `~/.cache/aidome-token/`)
- Windows: `%LOCALAPPDATA%\aidome-token\`

## For the AIdome admin

The server offers Entra sign-in once a Microsoft Entra ID trusted issuer is
active. The app registration it signs in as needs:

- **Expose an API**, with its application ID as the issuer's audience.
- **Allow public client flows** set to *Yes* (Authentication blade), for the
  device code sign-in.
- `api.requestedAccessTokenVersion` set to `2` in the app manifest, so Entra
  issues tokens whose issuer is `https://login.microsoftonline.com/<tenant>/v2.0`.
- If the trusted issuer pins the authorized party (`azp`), that app's ID is
  the one the helper signs in as. Otherwise the audience is used, when it is an
  application ID.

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
shared discovery fixture in `contracts/fixtures/client-discovery-entra.json`.
