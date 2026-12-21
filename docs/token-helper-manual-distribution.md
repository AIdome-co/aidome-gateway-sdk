# Internal: package `aidome-token` for a customer

> **Internal.** This page is for AIdome engineers. It covers the time until the `aidome-token`
> package is published on PyPI. After that, customers install it with
> `pipx install aidome-token`, and this process is retired.

The customer gets one zip, the **offline bundle**. Their IT installs it on every developer
machine, by hand or with their MDM, with no internet access needed. The bundle holds the
`aidome-token` wheel, every dependency for each supported platform pinned by hash, an installer
for each OS, the license files and the SBOM. Its README, `token-helper/packaging/CUSTOMER-README.md`,
is the customer's install guide.

```
 AIdome engineer                          customer IT                        developer
 ───────────────────────────              ──────────────────────────         ───────────────────
 1️⃣ release PR: set the version
 2️⃣ make bundle-token-helper  ──📦 zip──▶ 4️⃣ check the zip's SHA-256
 3️⃣ send zip + SHA-256 apart  ──🔑 hash─▶ 5️⃣ install (by hand or MDM)  ──▶  6️⃣ aidome-token setup
    and log the delivery                    /opt or Program Files              🔄 tokens renew
```

## What is supported

| | Covered |
|---|---|
| macOS | Apple silicon (arm64), macOS 11 or later |
| Windows | x64 and ARM64 |
| Linux | x64 and ARM64, glibc 2.17 or later (`manylinux2014`) |
| Python on the machine | 3.11, 3.12, 3.13, 3.14 (the customer installs it) |
| ❌ Not covered | Intel Macs: `cryptography` publishes no x86_64 macOS wheel for the locked version, and the bundle never builds from source. Alpine/musl Linux. 32-bit Windows. |

To add a platform, add its wheel tag to `PLATFORMS` in `token-helper/packaging/build-bundle.sh`.
Every locked dependency must publish a wheel for that tag, or the build stops.

## 1. Cut a release version

A bundle refuses a `.dev` version, so every bundle a customer gets can be traced to one commit.
Keep the versions increasing: when the package reaches PyPI, `pip` has to see the PyPI release as
newer than any bundle a customer already has.

1. On a branch from `main`, set `version` in `token-helper/pyproject.toml` (for example
   `0.1.0`, then `0.1.1` for a fix and `0.2.0` for new features) and refresh the lock and SBOM:

   ```sh
   cd token-helper
   uv lock
   uv export --locked --no-dev --preview-features sbom-export --format cyclonedx1.5 \
     --output-file ../sbom/token-helper.cdx.json
   ```

2. If a dependency changed, update the `aidome-token` table in
   [third-party-licenses.md](third-party-licenses.md) and get the license review done before the
   bundle leaves AIdome. The bundle redistributes every dependency.
3. Open a PR, get it reviewed and merged, then tag the merge commit
   `aidome-token-v<version>` and push the tag.

## 2. Build the bundle

From a clean checkout of the tag:

```sh
git checkout aidome-token-v<version>
make bundle-token-helper
```

`make bundle-token-helper` first runs the full `package-token-helper` gate: lint, format, type
check, tests, bandit, pip-audit, build, twine check, and a clean-venv smoke install. Then
`token-helper/packaging/build-bundle.sh`:

1. Stops if the version is a development build or `token-helper/` has uncommitted changes.
2. Writes `requirements.txt`: the lockfile's runtime dependencies with their hashes, plus
   `aidome-token` itself pinned to the hash of the wheel just built.
3. Downloads binary wheels only (`--only-binary=:all:`) for each platform and Python above,
   checked against those hashes.
4. Adds the installers, the customer README, `LICENSE`, `NOTICE`, the third-party licenses, the
   SBOM and `BUILD-INFO.txt` (version, commit, build time, platforms).
5. Writes `SHA256SUMS` over every file, then zips the folder.

Output, about 30 MB:

```
token-helper/dist/aidome-token-<version>.zip
token-helper/dist/aidome-token-<version>.zip.sha256
```

The machine needs internet access to PyPI for step 3. For a test bundle from a branch, run
`ALLOW_DEV=1 ALLOW_DIRTY=1 token-helper/packaging/build-bundle.sh` after
`make package-token-helper`. Never send that bundle to a customer.

## 3. Check it before it leaves

On a machine of at least one supported platform, with the network off if you can:

```sh
unzip token-helper/dist/aidome-token-<version>.zip -d /tmp/check && cd /tmp/check/aidome-token-<version>
AIDOME_TOKEN_PREFIX=/tmp/check/opt AIDOME_TOKEN_BIN_DIR=/tmp/check/bin sh ./install-macos-linux.sh
/tmp/check/bin/aidome-token --help
/tmp/check/bin/aidome-token setup --help
```

Then check that the installers refuse a tampered bundle: change one byte of a wheel and run the
installer again. It must stop at the checksum check. Do this on Windows too before the first
Windows customer, because `install-windows.ps1` has not yet run on a real Windows machine.

## 4. Deliver it

- Send the zip through the customer's agreed secure file share, never as an email attachment.
- Send the **SHA-256 from the `.sha256` file through a different channel**, such as the
  customer's ticket or a message to their IT contact. That way a changed zip cannot come with a
  matching hash.
- Point their IT to the README inside the zip, and to *Google Workspace, Okta and Keycloak
  SSO* and *Push coding-tool settings with MDM* in the AIdome docs for what follows the install.
- Record the delivery in the customer's account notes: customer, version, commit (from
  `BUILD-INFO.txt`), zip SHA-256, date, and who sent it. When a fix ships, this record tells you
  who needs the new bundle.

## 5. Updates and fixes

A new bundle replaces the old one: the customer's IT runs the same installer again, or pushes the
new package through their MDM. Each developer's sign-in and tool settings stay, because they
live in the user's profile, not in the install folder.

For a security fix in `aidome-token` or a dependency, cut a patch version, rebuild, and send it
to every customer in the delivery records.

## When PyPI is ready

1. Publish the same version the newest bundle carries, or a newer one.
2. Tell customers they can switch to `pipx install aidome-token` (or keep their MDM package and
   point it at PyPI), and update the token-helper README's *Install* section.
3. Retire this page and `token-helper/packaging/`, or keep them for customers without internet
   access.
