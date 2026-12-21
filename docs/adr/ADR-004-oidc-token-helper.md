# ADR-004: Sign in at Google Workspace, Okta and Keycloak with a standard device-code flow

- Status: Proposed
- Date: 2026-12-20

## Context

ADR-003 ships `aidome-token` for Microsoft Entra ID. AIdome Core also trusts Google, Okta, Keycloak and other OpenID Connect issuers for the AI Gateway, so developers at those companies need the same command.

All three support the OAuth 2.0 Device Authorization Grant (RFC 8628) and publish its endpoint in their OpenID Connect discovery document. They differ in three ways that decide the design:

- Google's user access tokens are opaque; only its ID token is a JWT the gateway can validate. Its device client also needs a client secret to finish a sign-in and to refresh one.
- Okta's org authorization server issues access tokens only Okta can validate; a custom authorization server (`/oauth2/<id>`) issues tokens other services can.
- Keycloak enables the device grant per client.

## Decision

- Entra ID stays on MSAL (ADR-003). The others use one generic RFC 8628 client in `aidome_token.oidc`, built on the standard library, with no new dependency.
- Core lists them in the discovery document as `gateway_auth.oidc: [{provider, issuer, client_id, scopes?}]`, with `provider` one of `google`, `okta`, `keycloak`, `oidc`. `contracts/fixtures/client-discovery-oidc.json` is the synthetic shape both sides test against.
- The helper reads the device and token endpoints from the issuer's own `/.well-known/openid-configuration`, refuses a document that names another issuer (OpenID Connect Discovery 1.0, section 4.3) or an endpoint that is not `https`, and checks the issuer against the provider: exactly `https://accounts.google.com` for Google, a custom authorization server for Okta, a realm for Keycloak.
- The helper sends Google's ID token and every other provider's access token. This is a fixed rule, not an option.
- Default scopes: `openid email profile` for Google (all it allows for device clients), `openid profile offline_access` for Okta (to get a refresh token), `openid` otherwise. The discovery entry's `scopes` replace them.
- Google's client secret never appears in the public discovery document. The developer sets it in `AIDOME_TOKEN_CLIENT_SECRET`.
- Tokens and refresh tokens are cached per issuer and client in a second encrypted file next to the MSAL cache, with the same owner-only fallback. A cached token is reused until 60 seconds before it expires, then refreshed, then signed in again with a device code.

## Consequences

- One command covers every identity provider Core trusts for the gateway.
- Core must publish `gateway_auth.oidc` before developers at Google, Okta or Keycloak companies can use the helper without naming the issuer; until then they pass it on the command line ([ADR-006](ADR-006-issuer-from-config.md)).
- Google sign-in needs one extra value from the admin. An Okta tenant that has only the org authorization server cannot use the helper.
