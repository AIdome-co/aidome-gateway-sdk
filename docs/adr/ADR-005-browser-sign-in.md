# ADR-005: Sign in in the browser, with a device code as the fallback

- Status: Proposed
- Date: 2026-12-21

## Context

ADR-003 and ADR-004 sign in with a device code only. The open-source tools in
[oss-references.md](../oss-references.md) mostly default to the browser on a
desktop, with an authorization code and PKCE on a loopback redirect (RFC 8252):
int128/kubelogin, the AWS CLI, OpenCode's OIDC identities and Codex's gateway
sign-in. A device code is the default only in Azure/kubelogin and gh, and an
option elsewhere. Microsoft Entra Conditional Access policies often block the
device code flow, and a device code cannot reuse the browser session a
developer already has.

Each identity provider handles a loopback redirect differently:

- Entra ID matches a registered `http://localhost` on any port. MSAL picks one.
- Keycloak matches `http://127.0.0.1` redirects on any port.
- Okta matches the port too. Okta staff confirmed on its developer forum that it
  does not implement the any-port rule of RFC 8252, section 7.3.
- Google's device client type (TVs and Limited Input devices) takes no redirect.
  A browser sign-in needs a separate Desktop app client.

## Decision

- Where a browser can be opened, a new sign-in happens there; otherwise, and
  with `--device-code`, it uses the device code as before. No browser means an
  SSH session (`SSH_CONNECTION` or `SSH_TTY`), Linux without `DISPLAY`,
  `WAYLAND_DISPLAY` or WSL, or no browser registered with Python's
  `webbrowser`.
- Entra ID uses MSAL's `acquire_token_interactive`, after the silent sign-in,
  with a 5 minute timeout and `--username` as the login hint.
- Okta and Keycloak use an authorization code with PKCE (S256), `state` and
  RFC 9207 `iss` checks, on the fixed redirect
  `http://127.0.0.1:53682/callback`. One fixed value works at all three
  providers and is the only one admins register. 53682 is the port rclone's
  sign-in uses. When the port is taken, the helper says so and signs in with a
  device code.
- Google keeps the device code, so admins keep one client and developers one
  client secret.
- The cache, the refresh and the token sent to the gateway do not change.

## Consequences

- Admins register one redirect URI per app: `http://localhost` (Entra ID,
  mobile and desktop platform) or `http://127.0.0.1:53682/callback` (Okta,
  Keycloak). Okta also needs the Authorization Code grant on the app and in
  the authorization server's access policy. Without them the browser shows the
  provider's redirect error, and the helper says to run `--device-code` once
  its 5 minute wait ends.
- A developer at a desktop signs in with the browser session they already
  have, without copying a code, and Conditional Access policies that block
  device codes no longer block the helper.
- No new dependency: the loopback receiver is the standard library's
  `http.server`.
