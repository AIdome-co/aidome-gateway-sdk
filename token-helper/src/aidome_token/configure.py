"""``aidome-token setup``: point the installed coding tools at the AI Gateway.

Writes Codex, OpenCode 2.x, Goose, Hermes and Claude Code settings so that each tool runs
``aidome-token`` itself and renews the token on its own. Each file is the
tool's own per-user file, in the place the tool reads it; settings the user
already has are kept, and the old file is copied next to it first.

Nothing here reads or writes a token. The settings carry only the command.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

TOOLS = ("codex", "opencode", "goose", "hermes", "claude")
#: The tools that can keep the user's own subscription login (``--own-login``).
OWN_LOGIN_TOOLS = ("codex", "claude")
HELPER = "aidome-token"


class SetupError(Exception):
    """A tool's file could not be updated safely; the file is left as it was."""


@dataclass
class Machine:
    """Where the tools keep their files. Tests replace every part."""

    home: Path
    environ: Mapping[str, str]
    windows: bool = sys.platform == "win32"
    which: Callable[[str], str | None] = shutil.which
    stamp: str = field(default_factory=lambda: time.strftime("%Y%m%d-%H%M%S"))
    run: Callable[[Sequence[str]], str] = field(default=lambda cmd: _output(cmd))
    #: Where ``_write`` copied each file it replaced.
    backups: dict[Path, Path] = field(default_factory=dict)

    @classmethod
    def current(cls) -> Machine:
        return cls(home=Path.home(), environ=os.environ)

    def env_path(self, name: str) -> Path | None:
        value = self.environ.get(name, "").strip()
        return Path(value) if value else None


def _output(cmd: Sequence[str]) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            list(cmd), capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout


def _write(machine: Machine, path: Path, text: str) -> None:
    machine.backups.pop(path, None)
    if path.exists() and path.read_bytes() == text.encode("utf-8"):
        return  # set up like this already, so there is nothing to back up
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(f"{path.name}.aidome-backup-{machine.stamp}")
        n = 0
        while backup.exists():  # never overwrite an earlier backup
            n += 1
            backup = path.with_name(f"{path.name}.aidome-backup-{machine.stamp}-{n}")
        shutil.copy2(path, backup)
        machine.backups[path] = backup
    path.write_text(text, encoding="utf-8", newline="\n")


def _read(path: Path) -> str:
    try:  # utf-8-sig: Windows editors and PowerShell may start the file with a mark
        return path.read_text(encoding="utf-8-sig") if path.exists() else ""
    except UnicodeDecodeError as exc:
        raise SetupError(f"{path} is not UTF-8 text; save it as UTF-8, then rerun") from exc


def _with_json_output(args: list[str]) -> list[str]:
    """The helper's arguments for a tool that reads the expiry from its output."""
    return ["json" if a == "raw" else a for a in args]


def _with_headers_output(args: list[str]) -> list[str]:
    """The helper's arguments for a tool that reads extra headers from its output."""
    return ["headers" if a == "raw" else a for a in args]


def _shell_command(machine: Machine, args: list[str]) -> str:
    """The helper as one line, quoted for the shell the tool runs it in."""
    argv = [HELPER, *args]
    if not machine.windows:
        return shlex.join(argv)
    return " ".join(_cmd_quote(arg) for arg in argv)


def _cmd_quote(arg: str) -> str:
    """``list2cmdline`` quotes spaces, but outside quotes cmd also reads ``&`` and others."""
    quoted = subprocess.list2cmdline([arg])
    return f'"{arg}"' if quoted == arg and re.search(r"[&|<>^(),;=]", arg) else quoted


# --- Codex -----------------------------------------------------------------------
# $CODEX_HOME/config.toml, else ~/.codex/config.toml, on every platform.


_CODEX_OWN_LOGIN = """\
requires_openai_auth = true

[model_providers.aidome.gateway_oauth]
delivery = { kind = "header", name = "X-AIdome-Token" }

[model_providers.aidome.gateway_oauth.credential_export]
"""


def codex(
    machine: Machine, server: str, model: str, args: list[str], own_login: bool = False
) -> Path:
    """With ``own_login``, Codex keeps its ChatGPT login as ``Authorization`` and
    sends the helper's token in ``X-AIdome-Token``. Codex then chooses the model
    from the ChatGPT plan and rejects other names, so none is written or kept."""
    path = (machine.env_path("CODEX_HOME") or machine.home / ".codex") / "config.toml"
    kept: list[str] = []
    top = True
    skip = False
    for line in _read(path).splitlines():
        header = re.match(r"\s*\[+\s*([^\]]+?)\s*\]+", line)
        if header:
            top = False
            name = header.group(1).replace('"', "")
            skip = name == "model_providers.aidome" or name.startswith("model_providers.aidome.")
        if skip or (top and re.match(r"\s*(model|model_provider)\s*=", line)):
            continue
        kept.append(line)
    rest = "\n".join(kept).strip("\n")
    text = (
        'model_provider = "aidome"\n'
        + (f"model = {json.dumps(model)}\n" if not own_login else "")
        + (f"{rest}\n" if rest else "")
        + "\n[model_providers.aidome]\n"
        'name = "AIdome"\n'
        f"base_url = {json.dumps(server + '/v1')}\n"
        'wire_api = "responses"\n'
        + (_CODEX_OWN_LOGIN if own_login else "\n[model_providers.aidome.auth]\n")
        + f"command = {json.dumps(HELPER)}\n"
        f"args = [{', '.join(json.dumps(a) for a in args)}]\n"
    )
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise SetupError(f"{path} could not be read as TOML ({exc}); fix it, then rerun") from exc
    _write(machine, path, text)
    return path


# --- OpenCode 2.x ------------------------------------------------------------------
# The global config: $XDG_CONFIG_HOME/opencode, else ~/.config/opencode, on every
# platform. OpenCode 1.x has no command identity. It keeps a token that comes without
# an expiry for five minutes, past the end of a short one, so its command asks for
# --format json. It picks the model before the list from discovery arrives, so the
# chosen model is also written under models; the list is added to it.


def opencode(machine: Machine, server: str, model: str, args: list[str]) -> Path:
    # The full path: on Windows npm installs opencode.cmd, which "opencode" does not start.
    executable = machine.which("opencode")
    if not executable:
        raise SetupError("opencode was not found on PATH; install OpenCode 2.x, then rerun")
    version = re.search(r"(\d+)\.\d+", machine.run([executable, "--version"]))
    if not version or int(version.group(1)) < 2:
        raise SetupError("OpenCode 1.x cannot run the helper; update to 2.x or use a PAT")
    base = (machine.env_path("XDG_CONFIG_HOME") or machine.home / ".config") / "opencode"
    path = next(
        (p for p in (base / "opencode.jsonc", base / "opencode.json") if p.exists()),
        base / "opencode.json",
    )
    try:
        doc = json.loads(_read(path) or "{}")
    except json.JSONDecodeError as exc:
        raise SetupError(
            f"{path} has comments or is not plain JSON; add the AIdome identity by hand"
        ) from exc
    if not isinstance(doc, dict):
        raise SetupError(f"{path} is not a JSON object")
    identities, providers = doc.setdefault("identities", {}), doc.setdefault("providers", {})
    if not isinstance(identities, dict) or not isinstance(providers, dict):
        raise SetupError(f"{path} has identities or providers that is not a JSON object")
    doc.setdefault("$schema", "https://opencode.ai/config.json")
    old = providers.get("aidome")
    models = old.get("models") if isinstance(old, dict) else None
    models = models if isinstance(models, dict) else {}
    doc["model"] = f"aidome/{model}"
    identities["aidome"] = {
        "type": "command",
        "name": "AIdome",
        "command": [HELPER, *_with_json_output(args)],
    }
    providers["aidome"] = {
        "name": "AIdome",
        "package": "@opencode/ai/providers/openai-compatible",
        "settings": {"baseURL": server + "/v1"},
        "discovery": {"format": "openrouter", "path": "/v1/models"},
        "models": {model: {}, **models},
        "identity": "aidome",
    }
    _write(machine, path, json.dumps(doc, indent=2) + "\n")
    return path


# --- Goose -------------------------------------------------------------------------
# custom_providers/ under Goose's config dir: $GOOSE_PATH_ROOT/config, else
# %APPDATA%\Block\goose\config on Windows, else $XDG_CONFIG_HOME/goose or
# ~/.config/goose (macOS included).


def goose(machine: Machine, server: str, model: str, args: list[str]) -> Path:
    root = machine.env_path("GOOSE_PATH_ROOT")
    if root and root.is_absolute():
        base = root / "config"
    elif machine.windows:
        appdata = machine.env_path("APPDATA") or machine.home / "AppData" / "Roaming"
        base = appdata / "Block" / "goose" / "config"
    else:
        base = (machine.env_path("XDG_CONFIG_HOME") or machine.home / ".config") / "goose"
    path = base / "custom_providers" / "aidome.json"
    doc = {
        "name": "aidome",
        "engine": "openai",
        "display_name": "AIdome",
        "base_url": server + "/v1/chat/completions",
        "models": [{"name": model, "context_limit": 128000}],
        "requires_auth": True,
        "auth": {"command": HELPER, "args": args, "refresh_interval": 300},
    }
    _write(machine, path, json.dumps(doc, indent=2) + "\n")
    return path


# --- Hermes ------------------------------------------------------------------------
# $HERMES_HOME/config.yaml, else %LOCALAPPDATA%\hermes on Windows, else ~/.hermes.
# Hermes reads the expiry from JSON output, so its command asks for --format json, and
# runs it through the system shell (cmd on Windows).


def hermes(machine: Machine, server: str, model: str, args: list[str]) -> Path:
    home = machine.env_path("HERMES_HOME")
    if not home:
        if machine.windows:
            local = machine.env_path("LOCALAPPDATA") or machine.home / "AppData" / "Local"
            home = local / "hermes"
        else:
            home = machine.home / ".hermes"
    path = home / "config.yaml"
    command = _shell_command(machine, _with_json_output(args))
    block = (
        "  aidome:\n"
        f"    base_url: {json.dumps(server + '/v1')}\n"
        "    api_mode: chat_completions\n"
        f"    model: {json.dumps(model)}\n"
        f"    key_cmd: {json.dumps(command)}\n"
    )
    old = _read(path)
    lines = old.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(r"providers:", line)), None)
    if start is None:
        text = old.rstrip("\n") + ("\n\n" if old.strip() else "") + "providers:\n" + block
    else:
        if not re.fullmatch(r"providers:[ \t]*(\{[ \t]*\})?[ \t]*(#.*)?\n?", lines[start]):
            raise SetupError(f"{path} writes providers on one line; add the AIdome block by hand")
        end = start + 1  # the providers block runs while lines are indented or blank
        while end < len(lines) and (lines[end].startswith((" ", "\t")) or not lines[end].strip()):
            end += 1
        body = [line for line in _without_entry(lines[start + 1 : end], "aidome")]
        indent = next((re.match(r"[ \t]+", ln) for ln in body if ln.strip()), None)
        if indent and indent.group(0) != "  ":
            raise SetupError(f"{path} indents providers differently; add the AIdome block by hand")
        text = "".join([*lines[:start], "providers:\n", block, *body, *lines[end:]])
    _write(machine, path, text)
    return path


def _without_entry(body: list[str], name: str) -> list[str]:
    """Drop ``name:`` and its nested lines from a providers block."""
    out: list[str] = []
    skipping = False
    for line in body:
        if re.match(r"[ \t]+\S", line) and not re.match(r"[ \t]{3,}", line):
            skipping = line.strip().split(":", 1)[0].strip("'\"") == name
        if not skipping:
            out.append(line)
    return out


# --- Claude Code -------------------------------------------------------------------
# $CLAUDE_CONFIG_DIR/settings.json, else ~/.claude/settings.json (%USERPROFILE% on
# Windows). Claude Code runs apiKeyHelper through the system shell (cmd on Windows),
# sends its output as Authorization: Bearer and x-api-key, and reruns it every five
# minutes, on a 401 or 403, and when the cached JWT has expired. customHeadersHelper
# (2.1.341 and later) runs on the same occasions and prints a JSON object of headers.


CLAUDE_CREDENTIALS = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")


def claude(
    machine: Machine, server: str, model: str, args: list[str], own_login: bool = False
) -> Path:
    """With ``own_login``, Claude Code keeps its Claude login as ``Authorization``, and
    ``customHeadersHelper`` adds the helper's token in ``X-AIdome-Token``. Any other
    credential would be sent in place of that login. Those are the user's to remove."""
    path = (machine.env_path("CLAUDE_CONFIG_DIR") or machine.home / ".claude") / "settings.json"
    try:
        doc = json.loads(_read(path) or "{}")
    except json.JSONDecodeError as exc:
        raise SetupError(f"{path} is not plain JSON; add the AIdome settings by hand") from exc
    if not isinstance(doc, dict):
        raise SetupError(f"{path} is not a JSON object")
    env = doc.setdefault("env", {})
    if not isinstance(env, dict):
        raise SetupError(f"{path} has an env that is not a JSON object")
    headers = doc.get("customHeadersHelper")
    ours = isinstance(headers, str) and HELPER in headers
    if own_login:
        others = ["apiKeyHelper"] if doc.get("apiKeyHelper") else []
        others += [f"env.{name}" for name in CLAUDE_CREDENTIALS if env.get(name)]
        if others:
            raise SetupError(
                f"{path} sets {' and '.join(others)}, which Claude Code sends in place of "
                "your Claude login; remove that, and model if an earlier setup wrote it, "
                "then rerun"
            )
        if headers and not ours:
            raise SetupError(
                f"{path} already has a customHeadersHelper, and Claude Code runs only one; "
                "remove it, then rerun"
            )
        doc["customHeadersHelper"] = _shell_command(machine, _with_headers_output(args))
    else:
        doc["apiKeyHelper"] = _shell_command(machine, args)
        if ours:  # from --own-login: AIdome refuses its token in both places
            del doc["customHeadersHelper"]
    env["ANTHROPIC_BASE_URL"] = server
    if model:
        doc["model"] = model
    _write(machine, path, json.dumps(doc, indent=2) + "\n")
    return path


WRITERS: dict[str, Callable[[Machine, str, str, list[str]], Path]] = {
    "codex": codex,
    "opencode": opencode,
    "goose": goose,
    "hermes": hermes,
    "claude": claude,
}


@dataclass
class Result:
    tool: str
    status: str  # "done", "skipped", "failed"
    detail: str
    backup: Path | None = None


def configure(
    machine: Machine,
    server: str,
    model: str,
    helper_args: list[str],
    tools: Sequence[str] | None = None,
    own_login: bool = False,
) -> list[Result]:
    """Write each tool's settings. Without ``tools``, every installed one.

    ``own_login`` is for ``OWN_LOGIN_TOOLS`` only. Codex gets no ``model`` with it.
    """
    results = []
    for tool in tools or (OWN_LOGIN_TOOLS if own_login else TOOLS):
        if not tools and not machine.which(tool):
            results.append(Result(tool, "skipped", "not installed"))
            continue
        try:
            if own_login:
                write = {"codex": codex, "claude": claude}[tool]
                path = write(machine, server, model, helper_args, own_login=True)
            else:
                path = WRITERS[tool](machine, server, model, helper_args)
        except (SetupError, OSError) as exc:
            results.append(Result(tool, "failed", str(exc)))
        else:
            results.append(Result(tool, "done", str(path), machine.backups.get(path)))
    return results
