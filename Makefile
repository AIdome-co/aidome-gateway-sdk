.PHONY: sync-python check-python test-python build-python package-python check-typescript test-typescript build-typescript package-typescript sync-token-helper check-token-helper test-token-helper build-token-helper package-token-helper bundle-token-helper examples check

sync-python:
	cd python && uv sync --locked --all-extras

check-python: sync-python
	cd python && uv run --locked ruff check .
	cd python && uv run --locked ruff format --check .
	cd python && uv run --locked mypy src
	cd python && uv run --locked bandit -ll -q -r src
	uv run --project python --locked detect-secrets-hook --baseline .secrets.baseline --exclude-files 'sbom/.*\.cdx\.json$$|^\.secrets\.baseline$$' --exclude-lines '(?i)(aidome_(core|docs)_main:|sha-?256|implementation commit:)' $$(git ls-files)
	cd python && mkdir -p .pip-audit-cache/pip .pip-audit-cache/http && uv export --locked --all-extras --format requirements.txt --no-emit-project --output-file ./.pip-audit-cache/requirements.txt >/dev/null
	cd python && PIP_CACHE_DIR="$$PWD/.pip-audit-cache/pip" uv run --locked pip-audit --strict --cache-dir ./.pip-audit-cache/http --requirement ./.pip-audit-cache/requirements.txt

test-python: check-python
	cd python && uv run --locked pytest -q

build-python: test-python
	cd python && uv run --locked python -m build
	cd python && uv run --locked python -m twine check dist/*

package-python: build-python
	cd python && smoke_dir=$$(mktemp -d ./.package-smoke.XXXXXX) && trap 'rm -rf "$$smoke_dir"' EXIT && python -m venv "$$smoke_dir" && "$$smoke_dir/bin/python" -m pip install dist/*.whl && "$$smoke_dir/bin/python" -m pip check && "$$smoke_dir/bin/python" -c 'import socket; socket.socket.connect=lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected network")); import aidome_gateway; assert aidome_gateway.__version__ == "0.2.0.dev0"'

sync-token-helper:
	cd token-helper && uv sync --locked

check-token-helper: sync-token-helper
	cd token-helper && uv run --locked ruff check .
	cd token-helper && uv run --locked ruff format --check .
	cd token-helper && uv run --locked mypy src
	cd token-helper && uv run --locked bandit -ll -q -r src
	cd token-helper && mkdir -p .pip-audit-cache/pip .pip-audit-cache/http && uv export --locked --format requirements.txt --no-emit-project --output-file ./.pip-audit-cache/requirements.txt >/dev/null
	cd token-helper && PIP_CACHE_DIR="$$PWD/.pip-audit-cache/pip" uv run --locked pip-audit --strict --cache-dir ./.pip-audit-cache/http --requirement ./.pip-audit-cache/requirements.txt

test-token-helper: check-token-helper
	cd token-helper && uv run --locked pytest -q

build-token-helper: test-token-helper
	cd token-helper && uv run --locked python -m build
	cd token-helper && uv run --locked python -m twine check dist/*

package-token-helper: build-token-helper
	cd token-helper && smoke_dir=$$(mktemp -d ./.package-smoke.XXXXXX) && trap 'rm -rf "$$smoke_dir"' EXIT && python -m venv "$$smoke_dir" && "$$smoke_dir/bin/python" -m pip install dist/*.whl && "$$smoke_dir/bin/python" -m pip check && "$$smoke_dir/bin/aidome-token" --help >/dev/null && "$$smoke_dir/bin/python" -c 'import socket; socket.socket.connect=lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected network")); import aidome_token.cli'

bundle-token-helper: package-token-helper
	sh token-helper/packaging/build-bundle.sh

check-typescript:
	cd typescript && npm ci
	cd typescript && npm run lint
	cd typescript && npm run typecheck
	cd typescript && npm audit --audit-level=high

test-typescript: check-typescript
	cd typescript && npm test

build-typescript: test-typescript
	cd typescript && npm run build

package-typescript: build-typescript
	cd typescript && npm pack --dry-run
	cd typescript && tarball=$$(npm pack --silent) && smoke_dir=$$(mktemp -d "$$PWD/.package-smoke.XXXXXX") && trap 'rm -rf "$$smoke_dir"' EXIT && npm install --prefix "$$smoke_dir" "$$PWD/$$tarball" && cd "$$smoke_dir" && node --input-type=module -e 'import net from "node:net"; net.Socket.prototype.connect = function () { throw new Error("unexpected network access during import") }; const m = await import("@aidome/gateway-sdk"); if (!m.GatewayConfig || !m.MCPClient) process.exit(1)'

examples:
	cd python && uv run --locked python ../examples/python/fixture_demo.py
	cd typescript && npx tsx ../examples/typescript/fixture-demo.ts

check: package-python package-typescript package-token-helper examples
