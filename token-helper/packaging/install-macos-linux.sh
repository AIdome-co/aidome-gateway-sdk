#!/bin/sh
# Install aidome-token for every user of this Mac or Linux machine, without internet access.
# Run as root from the unzipped bundle, for example as a Jamf or Intune shell script.
# Needs Python 3.11 or later. Running it again replaces the installed version.
set -eu

PREFIX="${AIDOME_TOKEN_PREFIX:-/opt/aidome-token}"
BIN_DIR="${AIDOME_TOKEN_BIN_DIR:-/usr/local/bin}"
cd "$(dirname "$0")"

PY=""
for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 &&
    "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    PY="$candidate"
    break
  fi
done
[ -n "$PY" ] || { echo "aidome-token needs Python 3.11 or later." >&2; exit 1; }

# Refuse a bundle that changed after AIdome built it.
if command -v sha256sum >/dev/null 2>&1; then
  sha256sum -c --quiet SHA256SUMS
else
  shasum -a 256 -c --quiet SHA256SUMS
fi

# Only ever remove a previous install of ours, never an arbitrary folder.
if [ -e "$PREFIX" ]; then
  [ -f "$PREFIX/pyvenv.cfg" ] || { echo "$PREFIX exists and is not an aidome-token install." >&2; exit 1; }
  rm -rf "$PREFIX"
fi
"$PY" -m venv "$PREFIX"
"$PREFIX/bin/python" -m pip install --quiet --disable-pip-version-check --no-index \
  --find-links ./wheels --require-hashes --requirement requirements.txt
mkdir -p "$BIN_DIR"
ln -sf "$PREFIX/bin/aidome-token" "$BIN_DIR/aidome-token"
"$BIN_DIR/aidome-token" --help >/dev/null
echo "aidome-token $(sed -n 's/^aidome-token \(.*\)/\1/p' BUILD-INFO.txt) installed in $PREFIX"
