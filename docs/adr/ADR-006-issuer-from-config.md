# ADR-006: Sign in at an issuer the server does not list

- Status: Proposed
- Date: 2026-12-21

## Context

ADR-003 and ADR-004 take the issuer, the client and the scopes from the server's discovery document. AIdome Core lists only Microsoft Entra ID there today (`gateway_auth.entra`), even though it validates tokens from every trusted issuer, Google, Okta and Keycloak included. Until Core lists them, a developer at a Google, Okta or Keycloak company gets "does not offer single sign-on" and falls back to a personal access token.

The open-source tools in [oss-references.md](../oss-references.md) that sign in for a command-line tool take the issuer and client from their own configuration when no server names them: int128/kubelogin (`--oidc-issuer-url`, `--oidc-client-id`) and OpenCode's `oidc` identity (`issuer`, `client_id`). Companies push that configuration to managed machines with their MDM.

## Decision

- `--issuer` together with `--client-id` names an issuer the server does not list. `--scopes` replaces the default scopes for it, separated by spaces or commas.
- An issuer the server lists still wins: its client and scopes come from the server, and `--scopes` is ignored for it. `--issuer` without `--client-id` still only chooses among the listed issuers.
- The provider comes from the issuer URL: an Entra sign-in host is Entra ID, `https://accounts.google.com` is Google, `/oauth2/<id>` or an Okta domain is Okta, `/realms/<name>` is Keycloak, anything else is generic OpenID Connect. There is no `--provider` flag.
- A named issuer goes through the same checks as a listed one: a pinned Entra tenant, the provider's form for the others, the issuer's own discovery document naming the same issuer, and `https` endpoints only.
- Entra ID defaults to the scope `<client-id>/.default`, the scope Core lists when the gateway app signs in as itself. The others keep ADR-004's defaults.
- No new environment variables. The flags go into each tool's command, which an admin can distribute.

## Consequences

- Google, Okta and Keycloak companies can use the helper before Core lists their issuer, at the cost of handing out the issuer and client ID with the tool configuration.
- When the identity provider app changes, every pushed configuration must change too. Core listing every issuer removes that cost later; the flags stay useful as an override.
- Naming an issuer does not widen what the gateway accepts: it validates every token against its trusted issuers, so a token from an issuer the admin did not trust is still refused.
