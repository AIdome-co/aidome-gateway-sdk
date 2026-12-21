#!/bin/sh
# Build the offline aidome-token bundle we hand to customers until the package is on PyPI.
# Run from the repository root through `make bundle-token-helper`, which runs every
# package check first. Output: token-helper/dist/aidome-token-<version>.zip (+ .sha256).
set -eu

cd "$(dirname "$0")/.."
VERSION=$(uv run --locked python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
case "$VERSION" in
  *dev* | *+*)
    if [ "${ALLOW_DEV:-}" != "1" ]; then
      echo "Version $VERSION is a development build. Set a release version in pyproject.toml" >&2
      echo "first (see docs/token-helper-manual-distribution.md), or set ALLOW_DEV=1 for a test bundle." >&2
      exit 1
    fi
    ;;
esac
if [ -n "$(git status --porcelain -- . ':!dist')" ] && [ "${ALLOW_DIRTY:-}" != "1" ]; then
  echo "token-helper/ has uncommitted changes; a customer bundle must match a commit." >&2
  exit 1
fi

WHEEL="dist/aidome_token-$VERSION-py3-none-any.whl"
[ -f "$WHEEL" ] || { echo "$WHEEL is missing; run make package-token-helper first." >&2; exit 1; }

NAME="aidome-token-$VERSION"
OUT="dist/bundle/$NAME"
rm -rf "dist/bundle"
mkdir -p "$OUT/wheels"

# Every requirement is pinned to the lockfile with its hashes, and the helper's own wheel
# is pinned to the hash of the file we ship, so pip refuses anything else.
DEPS=$(mktemp)
trap 'rm -f "$DEPS"' EXIT
uv export --locked --no-dev --no-emit-project --format requirements.txt --output-file "$DEPS" >/dev/null
HASH=$(uv run --locked python -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$WHEEL")
{ echo "aidome-token==$VERSION --hash=sha256:$HASH"; cat "$DEPS"; } > "$OUT/requirements.txt"
cp "$WHEEL" "$OUT/wheels/"

# Binary wheels for each supported platform and Python (the helper's own wheel is already
# in place, so only the dependencies are downloaded). Intel Macs are not covered:
# cryptography publishes no x86_64 macOS wheel for the locked version.
PLATFORMS="macosx_11_0_arm64 win_amd64 win_arm64 manylinux2014_x86_64 manylinux2014_aarch64"
PYTHONS="3.11 3.12 3.13 3.14"
for platform in $PLATFORMS; do
  for python in $PYTHONS; do
    uv run --locked python -m pip download --quiet --only-binary=:all: --implementation cp \
      --platform "$platform" --python-version "$python" --require-hashes \
      --requirement "$DEPS" --dest "$OUT/wheels"
  done
done

cp packaging/install-macos-linux.sh packaging/install-windows.ps1 "$OUT/"
cp packaging/CUSTOMER-README.md "$OUT/README.md"
cp LICENSE NOTICE "$OUT/"
cp ../sbom/token-helper.cdx.json "$OUT/sbom.cdx.json"
cp ../docs/third-party-licenses.md "$OUT/THIRD-PARTY-LICENSES.md"
chmod 755 "$OUT/install-macos-linux.sh"
cat > "$OUT/BUILD-INFO.txt" <<EOF
aidome-token $VERSION
commit: $(git rev-parse HEAD)
built: $(date -u +%Y-%m-%dT%H:%M:%SZ)
platforms: $PLATFORMS
python: $PYTHONS
EOF

(cd "$OUT" && find . -type f ! -name SHA256SUMS | sed 's|^\./||' | LC_ALL=C sort \
  | while read -r f; do sha256sum "$f"; done > SHA256SUMS)
(cd dist/bundle && uv run --locked python -m zipfile -c "../$NAME.zip" "$NAME")
(cd dist && sha256sum "$NAME.zip" > "$NAME.zip.sha256")
echo "Built token-helper/dist/$NAME.zip"
cat "dist/$NAME.zip.sha256"
