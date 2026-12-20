# ADR-003: Ship the Entra token helper as a separate package in this repository

- Status: Proposed
- Date: 2026-12-20

## Context

AIdome Core can trust a customer's Microsoft Entra ID tenant for AI Gateway authentication and publishes the tenant, client and scope in its public discovery document (`/.well-known/aidome-client.json`, `gateway_auth.entra`). Coding tools need a command that signs the developer in and prints a token. The first version was written inside the Core repository (`tools/aidome-token`).

That command shares no code with Core, installs with `pipx` rather than as a container image, and runs on developer laptops on its own release schedule. Comparable products split the same way: clients that ship in the server's own binary or package stay in the server repository (Teleport `tsh`, Coder, Tailscale, Boundary, LiteLLM's `litellm-proxy login`), while desktop sign-in helpers ship separately (Pomerium `pomerium/cli`, Smallstep `smallstep/cli`, `Azure/kubelogin` for Entra, `int128/kubelogin`).

ADR-001 keeps this SDK a convenience boundary that never mints, stores or caches tokens.

## Decision

- Keep the helper in this repository under `token-helper/` as its own distribution, `aidome-token`, with its own `pyproject.toml`, lockfile, SBOM and CI job. It is not an extra of `aidome-gateway-sdk`, and `aidome_gateway` does not import it.
- The helper depends on MSAL and msal-extensions, signs in with the device code flow at an Entra tenant host only, and caches the sign-in in the OS keyring, or in an owner-only file where none exists.
- The SDK keeps ADR-001's boundary. A caller who wants Entra tokens passes a `token_provider` that runs `aidome-token`.
- The discovery document is a contract between Core and this repository: `contracts/fixtures/client-discovery-entra.json` is the synthetic shape both sides test against.

## Consequences

- One repository holds every AIdome client package for the Gateway, with one review and release process.
- The helper can be released without a Core release, and Core keeps only the discovery document and the OpenCode `auth.command` that invokes `aidome-token` by name.
- Publication of `aidome-token` waits for the same package-name, IP and security approvals as the SDK.
