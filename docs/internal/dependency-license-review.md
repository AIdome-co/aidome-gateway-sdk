# Runtime dependency license screen

This is a metadata screen for the local `0.1.0-dev` candidate, not legal approval to distribute it. The package manifests and lockfiles are the version authority. Runtime SBOMs are [Python](../../sbom/python.cdx.json) and [Node.js](../../sbom/typescript.cdx.json).

## Inventory

The Python SBOM contains 21 locked runtime components with both optional inference clients enabled. `uv export` currently leaves the SBOM license fields empty, so the package metadata for the resolved versions was checked separately. The `httpx2-jsfetch` 1.0 license expression was verified from its PyPI project metadata (`BSD-3-Clause`).

| Python runtime component(s) | Declared license metadata |
|---|---|
| `anthropic==2.22.0`, `openai==3.73.0`, `opentelemetry-api==1.46.2` | Apache-2.0 |
| `httpcore==1.0.9`, `httpcore2==2.18.1`, `httpx==0.29.0`, `httpx2==2.18.1`, `httpx2-jsfetch==1.0`, `idna==3.22` | BSD-3-Clause |
| `annotated-types==0.8.0`, `anyio==4.16.0`, `docstring-parser==0.18.0`, `h11==0.16.0`, `jiter==0.21.0`, `pydantic==2.14.4`, `pydantic-core==2.50.5`, `typing-inspection==0.4.5` | MIT |
| `certifi==2026.11.20` | MPL-2.0 |
| `sniffio==1.3.1` | MIT OR Apache-2.0 |
| `truststore==0.10.5` | MIT |
| `typing-extensions==4.16.0` | PSF-2.0 |

The Node SBOM contains nine runtime components and SPDX identifiers from `package-lock.json` metadata:

| Component(s) | License |
|---|---|
| `@anthropic-ai/sdk==1.22.0`, `openai==7.77.0`, `@opentelemetry/api==1.10.0` | Apache-2.0 |
| `@babel/runtime==7.29.20`, `@stablelib/base64==1.0.1`, `json-schema-to-ts==3.1.1`, `standardwebhooks==1.3.0`, `ts-algebra==2.0.0` | MIT |
| `fast-sha256==1.3.0` | Unlicense |

The `aidome-token` helper ([SBOM](../../sbom/token-helper.cdx.json)) is a separate package with its own lockfile. Its runtime graph has 12 components; licenses were read from the installed package metadata:

| `aidome-token` runtime component(s) | Declared license metadata |
|---|---|
| `msal==1.40.0`, `msal-extensions==1.3.1`, `pyjwt==2.15.1`, `charset-normalizer==3.5.3`, `urllib3==2.8.1` | MIT |
| `cffi==2.1.1` | MIT-0 |
| `requests==2.34.2` | Apache-2.0 |
| `cryptography==51.0.1` | Apache-2.0 OR BSD-3-Clause |
| `idna==3.22`, `pycparser==3.11` (Python 3.10) / `pycparser==3.12` (later) | BSD-3-Clause |
| `certifi==2026.11.20` | MPL-2.0 |
| `typing-extensions==4.16.0` | PSF-2.0 |

## Review status

- No GPL, AGPL, SSPL, or network-copyleft license appears in any of the three locked runtime graphs (SDK Python, SDK Node, `aidome-token`). Python's runtime graph includes MPL-2.0; the Node graph includes Unlicense. Confirm applicable attribution and redistribution obligations with AIdome's legal/IP reviewer before publication.
- Development tools are in the Python `dev` dependency group and Node `devDependencies`; both are excluded from runtime SBOMs and end-user install extras.
- No third-party source is copied into this repository. Package smoke checks inspect wheel and npm tarball contents; each includes the unmodified Apache-2.0 license and the project notice.
- The SDK repository and npm package remain private/local candidates. Package-name rights, IP approval, security sign-off, and final dependency-license approval remain open release gates.
