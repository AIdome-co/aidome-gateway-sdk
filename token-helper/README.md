# aidome-token

Sign in to the AIdome AI Gateway with your company account, at Microsoft Entra
ID, Google Workspace, Okta or your own Keycloak, and print a token that coding
tools use as their API key.

```sh
aidome-token --server https://<your-aidome-server> --format raw
```

- **stdout** carries the token and nothing else. Sign-in prompts and errors go
  to stderr.
- The first run opens your browser to sign in. Over SSH, or wherever no
  browser can be opened, or with `--device-code`, it shows a code to enter in
  a browser on any device instead. Later runs reuse or refresh the sign-in
  silently until your session ends.
- Personal access tokens keep working; this is an alternative for
  organizations that sign in with their own identity provider.

| Identity provider | Signs in through | Without a browser | Sends the gateway |
|---|---|---|---|
| Microsoft Entra ID | MSAL, in the browser | device code | access token |
| Google Workspace | device code only (see [Google Workspace](#google-workspace)) | device code | ID token (Google's access tokens are opaque) |
| Okta (custom authorization server) | authorization code + PKCE, in the browser | device code | access token |
| Keycloak | authorization code + PKCE, in the browser | device code | access token |

## Install

Requires Python 3.11 or later. The package is not published yet; from a
checkout of this repository:

```sh
pipx install ./token-helper
```

Customers get an offline bundle from AIdome until then: a zip with the wheel, every
dependency pinned by hash, and installers for macOS, Linux and Windows that their
IT can push with an MDM. It is built with `make bundle-token-helper`, and its install
guide is [`packaging/CUSTOMER-README.md`](packaging/CUSTOMER-README.md).

This is a separate package from `aidome-gateway-sdk`. The SDK never signs in or
caches tokens; this helper does both, so it ships on its own.

## Use it with a coding tool

### Set up every tool in one step

`aidome-token setup` signs you in once, then sets up each of these tools it
finds on your machine to run the helper itself, so the token renews on its own:
**Codex**, **OpenCode 2.x**, **Goose**, **Hermes** and **Claude Code**.

```sh
aidome-token setup --server https://<your-aidome-server> --model <model-id>
```

For Google Workspace, Okta or Keycloak, add `--issuer <issuer> --client-id
<client-id>` (and `--scopes` if your admin gives you scopes). Replace
`<model-id>` with a model your AIdome admin enabled.

| Tool | File it writes | What it keeps |
|---|---|---|
| Codex | `$CODEX_HOME/config.toml`, else `~/.codex/config.toml` | Your other settings; AIdome becomes the default `model_provider` |
| OpenCode 2.x | `opencode.json` (or an existing `opencode.jsonc`) in `$XDG_CONFIG_HOME/opencode`, else `~/.config/opencode` | Your other settings; adds the `aidome` identity and provider, and sets `model`. Models you added to that provider stay |
| Goose | `custom_providers/aidome.json` in `~/.config/goose`, `%APPDATA%\Block\goose\config` on Windows, or `$GOOSE_PATH_ROOT/config` | Its own file |
| Hermes | `config.yaml` in `$HERMES_HOME`, else `~/.hermes`, or `%LOCALAPPDATA%\hermes` on Windows | Your other settings and providers; adds or replaces `aidome` |
| Claude Code | `settings.json` in `$CLAUDE_CONFIG_DIR`, else `~/.claude` (`%USERPROFILE%\.claude` on Windows) | Your other settings; sets `apiKeyHelper`, `env.ANTHROPIC_BASE_URL` and `model` |

- Each changed file is first copied next to itself as
  `<file>.aidome-backup-<time>`, and `setup` prints that name. A file that is
  already right is not touched.
- If sign-in fails, nothing is changed. A file it cannot edit safely (an
  `opencode.jsonc` or Claude Code `settings.json` with comments, a Hermes `providers` block on one line or
  not indented by two spaces, an unreadable `config.toml`, or any file that is
  not UTF-8) is left as it was and reported with `!!`; add the settings below
  to it by hand. The other tools are still set up.
- Codex, OpenCode and Claude Code start with `<model-id>`. Goose and Hermes
  get an `aidome` provider with that model, and keep the default they have
  until you choose it.
- Set up OpenCode before this version? Run `aidome-token setup` again. The
  first `opencode run` failed with "Model unavailable", or used a model from
  another provider, because OpenCode chose the model before the list arrived
  from the server. The command also left out when the token expires, so
  OpenCode could keep using an expired one for a few minutes.
- `--tool codex` (repeatable) sets up only the tools you name.
  `--no-sign-in` writes the settings without signing in, for a script that
  runs before the user does, such as an MDM login script.
- The settings carry the `aidome-token` command, never a token.

### One tool at a time

**OpenCode** finds the helper by itself:

```sh
opencode auth login https://<your-aidome-server>
```

**Codex, Goose, Hermes and Claude Code** run the helper themselves and renew the token on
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
| The first time | Browser sign-in, or a device code without a browser | Your browser, or a code to enter in one |
| While the cached token is still valid | Prints the cached token, without calling the identity provider | Nothing |
| After the token expired | Gets a new one with the cached refresh token | Nothing |
| After your session ended (signed out, password changed, the admin revoked it, or it reached the limit your admin set) | Signs in again, the same way | Your browser, or a code to enter in one |

So whether you have to do anything depends on how the tool gets its key:

| How the tool gets its key | Renewal | What you do |
|---|---|---|
| Runs a command for each request, such as the AIdome SDKs' `token_provider` (below) | ✅ Automatic | Nothing, until your session ends |
| Runs a command on a timer and after a rejected key, such as Codex, Goose, Hermes and Claude Code ([set up below](#tools-that-run-the-helper-for-you)) | ✅ Automatic | Nothing, until your session ends |
| Runs the command once at sign-in and saves the result, such as OpenCode's `opencode auth login` | Manual | Run `opencode auth login https://<your-aidome-server>` again when OpenCode reports an expired key. It finishes without a browser while your session lasts. |
| Reads an environment variable you set, such as `OPENAI_API_KEY` | Manual | Set the variable again with `$(aidome-token …)` and restart the tool. Also silent while your session lasts. |

A tool that stores a key once and never asks again, for an unattended job or a
long-running service, is better served by a personal access token.

### Tools that run the helper for you

[`aidome-token setup`](#set-up-every-tool-in-one-step) writes the settings
below for you. These tools run `aidome-token` in the background and give it only a few seconds
to answer, too short to sign in. **Run it once in a terminal first** so a
sign-in is cached:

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

**Claude Code** (`~/.claude/settings.json`). Claude Code runs `apiKeyHelper`
through your shell, sends what it prints as both `Authorization: Bearer` and
`x-api-key`, and runs it again every 5 minutes, after the gateway rejects the
token, and when the cached token has expired
([Claude Code docs](https://code.claude.com/docs/en/llm-gateway-connect#rotate-credentials-with-apikeyhelper)).
The base URL has no `/v1`; Claude Code adds `/v1/messages`.

| Setting | Value |
|---|---|
| `apiKeyHelper` | `aidome-token --server https://<your-aidome-server> --format raw` |
| `env.ANTHROPIC_BASE_URL` | `https://<your-aidome-server>` |
| `model` | `<model-id>` |

If you are also signed in to claude.ai, Claude Code warns that two credentials
are set; run `/logout` in Claude Code to use the gateway.

## Keep your own subscription login

Codex, Claude Code and GitHub Copilot can go through AIdome and still use your company's
ChatGPT, Claude or Copilot plan instead of an API key. The tool keeps its own login, and your AIdome token
travels next to it in the `X-AIdome-Token` header. The gateway does not store the login.
**Your AIdome admin has to turn this on for each tool first.**

### Codex and Claude Code

Sign in to each tool with your company account (`codex login`, `claude auth login`), then
run this once:

```sh
aidome-token setup --server https://<your-aidome-server> --own-login
```

It signs you in to AIdome if needed and sets up both tools, or the one you have installed.
No file has to be edited by hand. `--tool codex` or `--tool claude` sets up one of them,
even if it is not on your `PATH`.

| Tool | What it writes |
|---|---|
| Codex | The `aidome` provider with your ChatGPT login kept. It removes `model`, because Codex then uses the models of your ChatGPT plan and rejects other names. Checked with Codex CLI 0.180.0. |
| Claude Code 2.1.341 or later | `env.ANTHROPIC_BASE_URL`, and `customHeadersHelper` with the command below. An older version ignores that setting, and AIdome then refuses the request. |

```sh
aidome-token --server https://<your-aidome-server> --format headers --no-prompt
```

- Your other settings stay. A changed file is copied first and `setup` prints where. Run it
  again at any time: a file that is already right is not touched.
- `--issuer`, `--client-id` and `--scopes` are written into the settings, so the tools can
  renew the token on their own. When your session ends, they fail instead of opening a
  browser. Run `aidome-token` with the same flags in a terminal again.
- The sign-in is kept for each issuer and client. If you run `aidome-token` yourself, use
  the same `--issuer` and `--client-id` as in the settings, or the tools will not find it.
- Claude Code sends an `apiKeyHelper`, `ANTHROPIC_AUTH_TOKEN` or `ANTHROPIC_API_KEY` in place
  of your Claude login. `setup` does not remove them. It leaves the file as it was and tells
  you which one to remove. If you used `setup` without `--own-login` before, that is the
  `apiKeyHelper` it wrote.

### GitHub Copilot

Copilot cannot add a header, so a small server on your computer does it:

```sh
aidome-token copilot --server https://<your-aidome-server>
```

It signs you in, then runs until you stop it. Your IT team points Copilot at it in
Copilot's managed settings, a file only an administrator can write:

| System | File |
|---|---|
| Windows | `%ProgramFiles%\GitHubCopilot\managed-settings.json` |
| macOS | `/Library/Application Support/GitHubCopilot/managed-settings.json` |
| Linux | `/etc/github-copilot/managed-settings.json` |

```json
{ "copilotInferenceUrl": "http://127.0.0.1:18193/copilot" }
```

- **Start it when the user signs in to the computer, as that user.** As a system service
  it would have another user's sign-in, or none. While it is not running, Copilot cannot
  answer.
- **Use it on computers with one user.** It listens on `127.0.0.1` only, but every
  program on the computer can reach that address, other users' programs too. A request
  through it counts as yours in AIdome.
- It passes on three paths to your AIdome server and nothing else. It follows no
  redirect, refuses requests from web pages, and logs and stores nothing.
- When your sign-in ends, Copilot shows the command to run. Copilot works again after
  it, without a restart.
- `--port` changes the port. `--issuer`, `--client-id`, `--scopes` and
  `--insecure-skip-tls-verify` work as [below](#options).
- Checked with Copilot CLI 1.0.129, not with VS Code or the Copilot app. GitHub does not
  list this setting in its reference, so test it again before you update Copilot.

## When the server does not list your identity provider

The server lists the identity providers it offers sign-in for in its discovery
document. Until it lists yours, your AIdome admin gives you the issuer and the
app (client) ID, and you add them to the command:

```sh
aidome-token --server https://<your-aidome-server> \
  --issuer https://<your-keycloak>/realms/<realm> \
  --client-id <client-id> --format raw
```

- **Every tool's command takes the same flags.** In the Codex and Goose `args`
  above, and in the Hermes `key_cmd`, add `"--issuer", "<issuer>",
  "--client-id", "<client-id>"` after the server.
- **The helper works out the provider from the issuer:** an Entra sign-in host
  is Entra ID, `https://accounts.google.com` is Google, `/oauth2/<id>` or an
  Okta domain is Okta, `/realms/<name>` is Keycloak, and anything else is a
  generic OpenID Connect provider. The same checks apply as for an issuer the
  server lists (see [What it trusts](#what-it-trusts)).
- **Scopes:** `--scopes` replaces the defaults, separated by spaces or commas.
  Entra ID defaults to `<client-id>/.default`; ask your admin for the scope if
  the gateway app's audience is not its client ID (for example
  `api://<app>/.default`). Google, Okta and Keycloak keep the defaults
  described in [For the AIdome admin](#for-the-aidome-admin).
- **An issuer the server lists wins:** its client and scopes from the server are
  used, and `--scopes` is ignored for it.
- The gateway still accepts only tokens from issuers your admin trusts. Naming
  an issuer here does not make the gateway trust it.

Your IT team can push these commands to managed machines with the tool
configuration, so nobody types them.

**OpenCode** runs the helper itself through a `command` identity, and runs it
again shortly before the token expires. Use `--format json`: with `raw`,
OpenCode does not know when the token expires and keeps it for 5 minutes
(`opencode.json`):

```json
{
  "identities": {
    "aidome": {
      "type": "command",
      "name": "AIdome",
      "command": [
        "aidome-token", "--server", "https://<your-aidome-server>",
        "--issuer", "<issuer>", "--client-id", "<client-id>", "--format", "json"
      ]
    }
  },
  "providers": {
    "aidome": {
      "name": "AIdome",
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": { "baseURL": "https://<your-aidome-server>/v1" },
      "discovery": { "format": "openrouter", "path": "/v1/models" },
      "identity": "aidome"
    }
  }
}
```

This is the OpenCode 2.x format; `identities` is there in 2.6.6, the version
this was checked against. OpenCode 1.x has no `identities`: use
`opencode auth login` above, which works only for an identity provider the
server lists.

## When the server's certificate is not trusted

A test server often has a self-signed certificate, or one from a private CA. The
helper then stops with `CERTIFICATE_VERIFY_FAILED`.

**The best fix** is a certificate from a public CA on the server: every tool trusts it
as it is. With a private CA, install its certificate on the machine. On macOS Python does
not read the Keychain, so also point `SSL_CERT_FILE` at a PEM file with your CA and the
public ones.

**For a test server**, `--insecure-skip-tls-verify` skips the check. `setup` also adds it
to the command it writes for each tool:

```sh
aidome-token setup --server https://<your-aidome-server> --model <model-id> \
  --insecure-skip-tls-verify
```

- **It covers the AIdome server only.** The identity provider, and any other host the
  server redirects to, is still checked. A Keycloak on the AIdome server's own address
  counts as the server.
- **Do not use it in production.** Anyone on the network can then pose as the server and
  choose the sign-in page you see. The helper prints a warning on every run.
- **It does not cover your coding tools.** They connect to the server themselves and
  refuse it until they trust its certificate:

| Tool | Where it looks for your CA certificate |
|---|---|
| Codex | The system certificate store, or the PEM file in `CODEX_CA_CERTIFICATE` |
| OpenCode 2.x | Not the system store: the PEM file in `NODE_EXTRA_CA_CERTS` (`opencode service set env NODE_EXTRA_CA_CERTS <pem>`, then `opencode service restart`) |
| Goose | The system certificate store |
| Hermes | The system certificate store, or `ssl_ca_cert: <pem>` on the `aidome` provider |
| Claude Code | The system certificate store, or the PEM file in `NODE_EXTRA_CA_CERTS` |

## Options

| Option | Meaning |
|---|---|
| `--server URL` | Your AIdome server. You can set `AIDOME_SERVER` instead. |
| `--format raw\|json\|headers` | `raw` (default): the token alone. `json`: `access_token`, the same value as `token`, `token_type`, `expires_on` (Unix time), `expires_in` (seconds left) and `expires_at` (ISO 8601, UTC). `headers`: `{"X-AIdome-Token": "<token>"}`, for a tool that reads extra request headers from a command. |
| `--no-prompt` | Fail when you have to sign in again, instead of opening a browser or showing a code. For a command that runs in the background. |
| `--issuer URL` | Which issuer to use when the server offers several, or, with `--client-id`, one it does not list ([see above](#when-the-server-does-not-list-your-identity-provider)). |
| `--client-id ID` | The application (client) ID to sign in as, when the server does not name one. |
| `--scopes LIST` | For an issuer the server does not list: the scopes to request, separated by spaces or commas. |
| `--username UPN` | Entra ID only: which cached account to use when you have several, and the account to suggest in the browser. |
| `--device-code` | Sign in with a code entered in a browser on any device, instead of opening one here. The default where no browser can be opened: over SSH, or on Linux without a display. |
| `--logout` | Forget the cached sign-in for that issuer and client. |
| `--insecure-skip-tls-verify` | For test servers: do not check the TLS certificate of `--server` ([see above](#when-the-servers-certificate-is-not-trusted)). |

`aidome-token setup` takes `--server`, `--issuer`, `--client-id`, `--scopes` and
`--insecure-skip-tls-verify` as above, plus:

| Option | Meaning |
|---|---|
| `--model ID` | Required without `--own-login`; with it, only Claude Code uses it. The default model in Codex, OpenCode and Claude Code, and the model of the `aidome` provider in Goose and Hermes. |
| `--tool NAME` | `codex`, `opencode`, `goose`, `hermes` or `claude`; repeat for several. Default: every one installed. |
| `--own-login` | Codex and Claude Code only: keep your ChatGPT or Claude login ([see above](#keep-your-own-subscription-login)). |
| `--no-sign-in` | Write the settings without signing in first. |

Google sign-in also needs the client secret of the Google OAuth client, which
the server never publishes. Your AIdome admin gives it to you; set it in
`AIDOME_TOKEN_CLIENT_SECRET`, in your profile and not only in one terminal. A
tool that starts without it can't renew the token, and may only say that the
command failed.

## What it trusts

- The issuer, the app to sign in as and the scopes come from the server's
  public discovery document, `https://<your-aidome-server>/.well-known/aidome-client.json`:
  `gateway_auth.entra` for Entra ID, `gateway_auth.oidc` for the others
  (`provider`, `issuer`, `client_id`, optional `scopes`), or from `--issuer`,
  `--client-id` and `--scopes` for an issuer the server does not list.
- `gateway_auth.oauth_client`, when the server publishes one, links the shared
  public client it registers for coding tools (`issuer`, `client_id`,
  `scopes`, `redirect_uri`). It is read only from the server's own origin, and
  used only as a public client with PKCE (S256), the authorization code flow
  and a `http://127.0.0.1:<port>/callback` redirect; browser sign-in then
  listens on that port. An Entra ID client there is left to `gateway_auth.entra`.
- Entra ID: it signs in only at a Microsoft Entra sign-in host, with a tenant
  ID (never `common` or `organizations`).
- Google: only at `https://accounts.google.com`. Okta: only at a custom
  authorization server (`/oauth2/<id>`), never the org authorization server,
  whose tokens only Okta can validate. Keycloak: only at a realm
  (`/realms/<name>`).
- For Google, Okta and Keycloak it reads the endpoints from the issuer's own
  `/.well-known/openid-configuration`, refuses one that names another issuer,
  and uses only `https` endpoints.
- Browser sign-in listens on `127.0.0.1` only, for one sign-in at a time, and
  closes the port when the answer arrives. It sends PKCE (S256) and a random
  `state`, ignores a redirect with any other `state`, refuses an answer whose
  `iss` names another issuer, and never logs or shows the code.
- It refuses a plain `http` AIdome server except for `localhost`.
- It checks every TLS certificate. `--insecure-skip-tls-verify` turns that off for the
  AIdome server's own origin, and for nothing else.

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
- **Authentication**, platform **Mobile and desktop applications**, redirect
  URI `http://localhost`, for the browser sign-in. Entra ID accepts it on any
  port, which MSAL picks.
- **Allow public client flows** set to *Yes* (Authentication blade), for the
  device code sign-in.
- Sign-in failing with `AADSTS7000218` (Entra asks for a client secret) means
  one of the two above is missing: `http://localhost` is a **Web** redirect URI
  instead of a mobile and desktop one, or public client flows are off. The
  helper names which one.
- `api.requestedAccessTokenVersion` set to `2` in the app manifest, so Entra
  issues tokens whose issuer is `https://login.microsoftonline.com/<tenant>/v2.0`.
- If the trusted issuer pins the authorized party (`azp`), that app's ID is
  the one the helper signs in as. Otherwise the audience is used, when it is an
  application ID.

### Google Workspace

- In the Google Cloud console, create an OAuth client of type **TVs and
  Limited Input devices**. Google allows only the `openid`, `email` and
  `profile` scopes for it, which is what the helper asks for. Google gives
  this client type no browser redirect, so Google sign-in always uses a
  device code.
- Trusted issuer: issuer `https://accounts.google.com`, audience the client ID
  (Google ID tokens carry it as `aud`).
- Give developers the client secret for `AIDOME_TOKEN_CLIENT_SECRET`. Google
  requires it to finish a device sign-in and to refresh one.

### Okta

- Create an OIDC **Native** app with the **Authorization Code** and **Device
  Authorization** grant types, and the sign-in redirect URI
  `http://127.0.0.1:53682/callback`. Okta matches the port too, so it must be
  exactly this.
- Use a custom authorization server (for example `default`), and allow the
  Authorization Code and Device Authorization grants in its access policy
  rule.
- Trusted issuer: `https://<your-okta-domain>/oauth2/<server-id>`, audience the
  authorization server's audience. The helper asks for `openid profile
  offline_access`, so Okta returns a refresh token.

### Keycloak

- Create a public OpenID Connect client. In its capability config keep
  **Standard flow** on and turn on **OAuth 2.0 Device Authorization Grant**.
  Add `http://127.0.0.1:53682/callback` to **Valid redirect URIs**.
- Trusted issuer: `https://<your-keycloak>/realms/<realm>`. Add an audience
  mapper to the client so its access tokens carry the audience the trusted
  issuer expects.
- To request more scopes than `openid`, list them in the discovery entry's
  `scopes`.
- If the server publishes a shared client for coding tools
  (`gateway_auth.oauth_client`), `aidome-token` signs in as that client on the
  callback port it names, so you do not need a client of your own. That client
  has no device-code sign-in, so where no browser can be opened, use a client
  of your own as above.

## Use it from the SDK

`aidome_token_provider()` (Python) and `aidomeTokenProvider()` (TypeScript) run
`aidome-token --format json` on the first request and keep the token in memory
until a minute before it expires, then run it again. The helper renews silently
from its own cache, so a browser opens only when your sign-in has ended. Its
prompts go to your terminal; errors never include the token. Leave out the
server to use `AIDOME_SERVER`.

```python
from aidome_gateway import GatewayConfig, aidome_token_provider

server = "https://<your-aidome-server>"
gateway = GatewayConfig(f"{server}/v1", aidome_token_provider(server))
```

```ts
import { GatewayConfig, aidomeTokenProvider } from "@aidome/gateway-sdk";

const server = "https://<your-aidome-server>";
const gateway = new GatewayConfig({ baseURL: `${server}/v1`, tokenProvider: aidomeTokenProvider({ server }) });
```

Pass `extra_args` / `extraArgs` for flags such as `--device-code` or `--issuer`.
The TypeScript provider is synchronous, so the first request waits for the
sign-in; sign in once with `aidome-token` before starting a server process.

## Development

From the repository root, `make package-token-helper` runs Ruff, mypy, Bandit,
pip-audit, the tests, the build and a wheel smoke test. The tests also read the
shared discovery fixtures in `contracts/fixtures/client-discovery-entra.json`
and `contracts/fixtures/client-discovery-oidc.json`.
