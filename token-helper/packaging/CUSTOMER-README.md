# aidome-token: offline install bundle

`aidome-token` signs your developers in to the AIdome AI Gateway with your company account and
gives their coding tools a token that renews by itself. This bundle installs it on machines
without access to the internet. Everything it needs is inside; nothing is downloaded.

| File | What it is |
|---|---|
| `install-macos-linux.sh` | Installs for every user of a Mac or Linux machine (run as root) |
| `install-windows.ps1` | Installs for every user of a Windows machine (run as an administrator) |
| `wheels/` | `aidome-token` and its dependencies, for every supported platform |
| `requirements.txt` | The exact versions and SHA-256 hashes the installers accept |
| `SHA256SUMS` | Checksums of every file in the bundle |
| `BUILD-INFO.txt` | Version and source commit of this bundle |
| `LICENSE`, `NOTICE`, `THIRD-PARTY-LICENSES.md`, `sbom.cdx.json` | License terms and the CycloneDX software bill of materials |

## Before you start

1. **Check the download.** Compare the SHA-256 of the zip with the value AIdome sent you
   separately:

   ```sh
   shasum -a 256 aidome-token-<version>.zip                                # macOS
   sha256sum aidome-token-<version>.zip                                    # Linux
   Get-FileHash -Algorithm SHA256 .\aidome-token-<version>.zip             # Windows
   ```

2. **Python 3.11 or later** must be installed on each machine. On Windows, install it for all
   users so the installer can find it when it runs as SYSTEM.

3. **Supported platforms:** macOS on Apple silicon, Windows x64 and ARM64, and Linux x64 and
   ARM64 with glibc 2.17 or later; Python 3.11 to 3.14. Intel Macs are not supported by this
   bundle.

Each installer checks every file against `SHA256SUMS`. pip then checks every package against
the hashes in `requirements.txt`, so a changed file stops the install.

## Install on one machine

```sh
unzip aidome-token-<version>.zip && cd aidome-token-<version>
sudo sh ./install-macos-linux.sh
```

```powershell
Expand-Archive .\aidome-token-<version>.zip -DestinationPath .
cd .\aidome-token-<version>
powershell.exe -ExecutionPolicy Bypass -File .\install-windows.ps1   # as an administrator
```

| | macOS and Linux | Windows |
|---|---|---|
| Installed in | `/opt/aidome-token` | `C:\Program Files\AIdome\aidome-token` |
| On every user's `PATH` as | `/usr/local/bin/aidome-token` | `...\aidome-token\Scripts`, added to the machine `PATH` (new sessions) |
| Change the location | `AIDOME_TOKEN_PREFIX`, `AIDOME_TOKEN_BIN_DIR` | `AIDOME_TOKEN_PREFIX` |

Running an installer again replaces the installed version, so the same steps upgrade.

## Install with your MDM

The bundle is about 30 MB. Deliver it as an app or package rather than as a script.

- **Microsoft Intune (Windows):** wrap the unzipped folder with the Microsoft Win32 Content Prep
  Tool and add it as a **Win32 app**.
  - Install command:
    `powershell.exe -ExecutionPolicy Bypass -File .\install-windows.ps1`, with install behavior
    **System**.
  - Detection rule: the file
    `%ProgramFiles%\AIdome\aidome-token\Scripts\aidome-token.exe` exists.
- **Jamf Pro or Intune (macOS):** put the unzipped folder in a package, then run
  `install-macos-linux.sh` from it as root, for example from the package's `postinstall` script:

  ```sh
  pkgbuild --root aidome-token-<version> \
    --install-location "/Library/Application Support/AIdome/aidome-token-bundle" \
    --scripts <folder with a postinstall that runs the installer> \
    --identifier <your.org>.aidome-token --version <version> aidome-token-<version>.pkg
  ```

- **Linux fleet tools** (Ansible, Puppet, Chef, or Intune for Linux): copy the folder and run
  `install-macos-linux.sh` as root.

## Then set up the coding tools

After the install, each developer runs one command. It signs them in and sets up Codex,
OpenCode 2.x, Goose, Hermes and Claude Code:

```sh
aidome-token setup --server https://<your-aidome-server> --model <model-id>
```

For Google Workspace, Okta or Keycloak, add `--issuer <issuer> --client-id <client-id>`. To
push the tool settings with your MDM as well, see *Push coding-tool settings with MDM* in the
AIdome documentation.

## Uninstall

- macOS and Linux: `sudo rm -rf /opt/aidome-token /usr/local/bin/aidome-token`
- Windows: delete `C:\Program Files\AIdome\aidome-token` and remove its `Scripts` folder from
  the machine `PATH`.

Each user's cached sign-in stays in their profile until they run `aidome-token --logout`.
