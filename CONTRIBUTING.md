# Contributing

These packages are in prerelease. Use synthetic data in tests. Do not commit live tokens, provider content, customer records, licensed-instance output, or source excerpts from other repositories.

For Python: `cd python`, run `uv sync --locked --all-extras`, then run Ruff, mypy, pytest, build, and Twine checks as listed in the root `Makefile`. Development tools are a dependency group and are not published as a package extra. For the `aidome-token` helper: `cd token-helper`, run `uv sync --locked`, then the same checks (`make package-token-helper` runs them all). For TypeScript: `cd typescript`, run `npm ci`, lint, typecheck, tests, build, and package inspection. Do not update package versions or publish artifacts without release approval.

When a Gateway operation changes, update the paired fixtures, `contracts/profile-matrix.yaml`, and the compatibility docs. Separate fixture results from licensed-instance qualification. Do not weaken validation, retry, TLS, scope, or redaction behavior to make a test pass.
