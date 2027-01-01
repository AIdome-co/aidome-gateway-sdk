import io
import json
import shlex
import subprocess
import sys
import tomllib
import urllib.error

import pytest

from aidome_token import cli, configure

SERVER = "https://aidome.example.com"
RAW = ["--server", SERVER, "--format", "raw"]
JSON = ["--server", SERVER, "--format", "json"]


def machine(tmp_path, *, env=None, windows=False, installed=configure.TOOLS, opencode="2.6.6"):
    return configure.Machine(
        home=tmp_path / "home",
        environ=env or {},
        windows=windows,
        which=lambda name: f"/bin/{name}" if name in installed else None,
        stamp="20261221-120000",
        run=lambda cmd: f"{opencode}\n",
    )


def backups(path):
    return sorted(p.name for p in path.parent.glob(path.name + ".aidome-backup-*"))


# --- Codex -----------------------------------------------------------------------


def test_codex_new_file(tmp_path):
    path = configure.codex(machine(tmp_path), SERVER, "m1", RAW)
    assert path == tmp_path / "home" / ".codex" / "config.toml"
    doc = tomllib.loads(path.read_text())
    assert doc["model_provider"] == "aidome"
    assert doc["model"] == "m1"
    provider = doc["model_providers"]["aidome"]
    assert provider["base_url"] == "https://aidome.example.com/v1"
    assert provider["wire_api"] == "responses"
    assert provider["auth"] == {"command": "aidome-token", "args": RAW}
    assert backups(path) == []


def test_codex_keeps_other_settings_and_replaces_its_own(tmp_path):
    m = machine(tmp_path)
    path = m.home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    old = (
        'model = "gpt-old"\nmodel_provider = "openai"\napproval_policy = "never"\n\n'
        '[mcp_servers.docs]\ncommand = "docs-mcp"\n\n'
        '[model_providers."aidome"]\nname = "stale"\nbase_url = "https://old.example.com/v1"\n\n'
        '[model_providers.aidome.auth]\ncommand = "old"\n\n'
        '[model_providers.other]\nname = "Other"\n'
    )
    path.write_text(old)
    configure.codex(m, SERVER, "m2", RAW)
    doc = tomllib.loads(path.read_text())
    assert (doc["model_provider"], doc["model"]) == ("aidome", "m2")
    assert doc["approval_policy"] == "never"
    assert doc["mcp_servers"]["docs"]["command"] == "docs-mcp"
    assert doc["model_providers"]["other"]["name"] == "Other"
    assert doc["model_providers"]["aidome"]["name"] == "AIdome"
    assert doc["model_providers"]["aidome"]["auth"]["args"] == RAW
    assert (path.parent / backups(path)[0]).read_text() == old


def test_codex_twice_gives_the_same_file(tmp_path):
    m = machine(tmp_path)
    first = configure.codex(m, SERVER, "m1", RAW).read_text()
    assert configure.codex(m, SERVER, "m1", RAW).read_text() == first


def test_codex_home_env(tmp_path):
    home = tmp_path / "codex-home"
    path = configure.codex(machine(tmp_path, env={"CODEX_HOME": str(home)}), SERVER, "m", RAW)
    assert path == home / "config.toml"


def test_codex_refuses_a_file_it_cannot_parse(tmp_path):
    m = machine(tmp_path)
    path = m.home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text("[broken\n")
    with pytest.raises(configure.SetupError, match="TOML"):
        configure.codex(m, SERVER, "m", RAW)
    assert path.read_text() == "[broken\n"
    assert backups(path) == []


# --- OpenCode ----------------------------------------------------------------------


def test_opencode_merges_into_the_global_config(tmp_path):
    m = machine(tmp_path)
    path = m.home / ".config" / "opencode" / "opencode.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"theme": "x", "providers": {"other": {"name": "O"}}}))
    assert configure.opencode(m, SERVER, "m", RAW) == path
    doc = json.loads(path.read_text())
    assert doc["theme"] == "x"
    assert doc["providers"]["other"] == {"name": "O"}
    # json, not raw: OpenCode reuses a token without an expiry for five minutes.
    assert doc["identities"]["aidome"] == {
        "type": "command",
        "name": "AIdome",
        "command": ["aidome-token", *JSON],
    }
    assert doc["model"] == "aidome/m"
    provider = doc["providers"]["aidome"]
    assert provider["identity"] == "aidome"
    assert provider["settings"] == {"baseURL": "https://aidome.example.com/v1"}
    assert provider["package"] == "@opencode/ai/providers/openai-compatible"


def test_opencode_lists_the_chosen_model(tmp_path):
    """OpenCode picks the model before the list from the server arrives."""
    m = machine(tmp_path)
    path = configure.opencode(m, SERVER, "openai/gpt-x", RAW)
    provider = json.loads(path.read_text())["providers"]["aidome"]
    assert provider["models"] == {"openai/gpt-x": {}}
    assert provider["discovery"] == {"format": "openrouter", "path": "/v1/models"}


def test_opencode_run_again_keeps_the_models_already_there(tmp_path):
    m = machine(tmp_path)
    path = configure.opencode(m, SERVER, "m1", RAW)
    doc = json.loads(path.read_text())
    doc["providers"]["aidome"]["models"]["m1"] = {"name": "My model"}
    path.write_text(json.dumps(doc))
    for model in ("m2", "m1"):
        configure.opencode(m, SERVER, model, RAW)
        doc = json.loads(path.read_text())
        assert doc["model"] == f"aidome/{model}"
        assert doc["providers"]["aidome"]["models"] == {"m1": {"name": "My model"}, "m2": {}}


@pytest.mark.parametrize("old", ["x", {}, {"models": None}, {"models": ["m1"]}])
def test_opencode_replaces_models_it_cannot_read(tmp_path, old):
    m = machine(tmp_path)
    path = m.home / ".config" / "opencode" / "opencode.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"providers": {"aidome": old}}))
    configure.opencode(m, SERVER, "m", RAW)
    assert json.loads(path.read_text())["providers"]["aidome"]["models"] == {"m": {}}
    assert backups(path)


def test_opencode_uses_an_existing_jsonc_and_xdg(tmp_path):
    xdg = tmp_path / "xdg"
    path = xdg / "opencode" / "opencode.jsonc"
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    m = machine(tmp_path, env={"XDG_CONFIG_HOME": str(xdg)})
    assert configure.opencode(m, SERVER, "m", RAW) == path


def test_opencode_refuses_a_file_with_comments(tmp_path):
    m = machine(tmp_path)
    path = m.home / ".config" / "opencode" / "opencode.jsonc"
    path.parent.mkdir(parents=True)
    path.write_text('{ // mine\n "theme": "x" }')
    with pytest.raises(configure.SetupError, match="by hand"):
        configure.opencode(m, SERVER, "m", RAW)
    assert path.read_text() == '{ // mine\n "theme": "x" }'


@pytest.mark.parametrize(
    "old", ["[]", '{"identities": []}', '{"providers": "x"}', '{"identities": null}']
)
def test_opencode_refuses_a_shape_it_cannot_edit(tmp_path, old):
    m = machine(tmp_path)
    path = m.home / ".config" / "opencode" / "opencode.json"
    path.parent.mkdir(parents=True)
    path.write_text(old)
    with pytest.raises(configure.SetupError, match="JSON object"):
        configure.opencode(m, SERVER, "m", RAW)
    assert path.read_text() == old
    assert backups(path) == []


def test_opencode_runs_the_file_found_on_the_path(tmp_path):
    """npm installs opencode.cmd on Windows, which the bare name does not start."""
    ran = []
    m = machine(tmp_path, windows=True)
    m.which = lambda name: rf"C:\npm\{name}.cmd"
    m.run = lambda cmd: ran.append(list(cmd)) or "2.6.6\n"
    configure.opencode(m, SERVER, "m", RAW)
    assert ran == [[r"C:\npm\opencode.cmd", "--version"]]


def test_opencode_named_but_not_installed(tmp_path):
    m = machine(tmp_path, installed=())
    m.run = lambda cmd: pytest.fail("nothing to run")
    with pytest.raises(configure.SetupError, match="not found"):
        configure.opencode(m, SERVER, "m", RAW)


@pytest.mark.parametrize("version", ["1.4.0", "", "opencode"])
def test_opencode_1x_is_refused(tmp_path, version):
    m = machine(tmp_path, opencode=version)
    with pytest.raises(configure.SetupError, match="1.x"):
        configure.opencode(m, SERVER, "m", RAW)
    assert not (m.home / ".config").exists()


# --- Goose -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("env", "windows", "expected"),
    [
        ({}, False, "home/.config/goose/custom_providers/aidome.json"),
        ({"XDG_CONFIG_HOME": "{t}/xdg"}, False, "xdg/goose/custom_providers/aidome.json"),
        (
            {"APPDATA": "{t}/roaming"},
            True,
            "roaming/Block/goose/config/custom_providers/aidome.json",
        ),
        ({}, True, "home/AppData/Roaming/Block/goose/config/custom_providers/aidome.json"),
        ({"GOOSE_PATH_ROOT": "{t}/root"}, True, "root/config/custom_providers/aidome.json"),
        ({"GOOSE_PATH_ROOT": "relative"}, False, "home/.config/goose/custom_providers/aidome.json"),
    ],
)
def test_goose_paths(tmp_path, env, windows, expected):
    env = {k: v.format(t=tmp_path) for k, v in env.items()}
    path = configure.goose(machine(tmp_path, env=env, windows=windows), SERVER, "m", RAW)
    assert path == tmp_path / expected


def test_goose_provider(tmp_path):
    doc = json.loads(configure.goose(machine(tmp_path), SERVER, "m1", RAW).read_text())
    assert doc["base_url"] == "https://aidome.example.com/v1/chat/completions"
    assert doc["models"] == [{"name": "m1", "context_limit": 128000}]
    assert doc["auth"] == {"command": "aidome-token", "args": RAW, "refresh_interval": 300}


# --- Hermes ------------------------------------------------------------------------


def hermes_doc(text):
    """The few YAML shapes Hermes files use here, read without a YAML library."""
    providers, current = {}, None
    in_block = False
    for line in text.splitlines():
        if line.startswith("providers:"):
            in_block = True
            continue
        if in_block and line.startswith("  ") and not line.startswith("   "):
            current = line.strip().rstrip(":")
            providers[current] = {}
        elif in_block and line.startswith("    "):
            key, value = line.strip().split(": ", 1)
            providers[current][key] = json.loads(value) if value.startswith('"') else value
        elif line.strip():
            in_block = False
    return providers


def test_hermes_new_file(tmp_path):
    path = configure.hermes(machine(tmp_path), SERVER, "m1", RAW)
    assert path == tmp_path / "home" / ".hermes" / "config.yaml"
    assert hermes_doc(path.read_text())["aidome"] == {
        "base_url": "https://aidome.example.com/v1",
        "api_mode": "chat_completions",
        "model": "m1",
        "key_cmd": "aidome-token --server https://aidome.example.com --format json",
    }


@pytest.mark.parametrize(
    ("windows", "expected"),
    [
        (False, f"aidome-token --server {SERVER} --scopes 'openid email' --format json"),
        (True, f'aidome-token --server {SERVER} --scopes "openid email" --format json'),
    ],
)
def test_hermes_quotes_the_helper_for_the_shell_it_runs_in(tmp_path, windows, expected):
    args = ["--server", SERVER, "--scopes", "openid email", "--format", "raw"]
    path = configure.hermes(machine(tmp_path, windows=windows), SERVER, "m", args)
    assert hermes_doc(path.read_text())["aidome"]["key_cmd"] == expected


def test_hermes_adds_to_existing_providers_and_keeps_the_rest(tmp_path):
    m = machine(tmp_path)
    path = m.home / ".hermes" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(
        'theme: dark\nproviders:\n  other:\n    base_url: "https://x.example.com"\n\n'
        "mcp_servers:\n  docs:\n    command: docs\n"
    )
    configure.hermes(m, SERVER, "m1", RAW)
    text = path.read_text()
    assert text.startswith("theme: dark\nproviders:\n  aidome:\n")
    assert '  other:\n    base_url: "https://x.example.com"\n' in text
    assert text.endswith("mcp_servers:\n  docs:\n    command: docs\n")
    assert set(hermes_doc(text)) == {"aidome", "other"}


def test_hermes_rerun_replaces_its_own_entry(tmp_path):
    m = machine(tmp_path)
    configure.hermes(m, SERVER, "m1", RAW)
    path = configure.hermes(m, SERVER, "m2", RAW)
    text = path.read_text()
    assert text.count("  aidome:") == 1
    assert hermes_doc(text)["aidome"]["model"] == "m2"


def test_hermes_empty_flow_mapping(tmp_path):
    m = machine(tmp_path)
    path = m.home / ".hermes" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("providers: {}\n")
    configure.hermes(m, SERVER, "m", RAW)
    assert set(hermes_doc(path.read_text())) == {"aidome"}


@pytest.mark.parametrize(
    "old",
    [
        "providers: {other: {base_url: x}}\n",
        "providers:\n    other:\n        base_url: x\n",
    ],
)
def test_hermes_refuses_shapes_it_cannot_edit(tmp_path, old):
    m = machine(tmp_path)
    path = m.home / ".hermes" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(old)
    with pytest.raises(configure.SetupError, match="by hand"):
        configure.hermes(m, SERVER, "m", RAW)
    assert path.read_text() == old


@pytest.mark.parametrize(
    ("env", "windows", "expected"),
    [
        ({"HERMES_HOME": "{t}/hh"}, False, "hh/config.yaml"),
        ({"LOCALAPPDATA": "{t}/local"}, True, "local/hermes/config.yaml"),
        ({}, True, "home/AppData/Local/hermes/config.yaml"),
    ],
)
def test_hermes_paths(tmp_path, env, windows, expected):
    env = {k: v.format(t=tmp_path) for k, v in env.items()}
    path = configure.hermes(machine(tmp_path, env=env, windows=windows), SERVER, "m", RAW)
    assert path == tmp_path / expected


# --- configure() and backups ---------------------------------------------------------


def test_backups_never_overwrite_each_other(tmp_path):
    m = machine(tmp_path)
    path = configure.goose(m, SERVER, "m1", RAW)
    configure.goose(m, SERVER, "m2", RAW)
    configure.goose(m, SERVER, "m3", RAW)
    names = backups(path)
    assert names == [
        "aidome.json.aidome-backup-20261221-120000",
        "aidome.json.aidome-backup-20261221-120000-1",
    ]
    assert '"m1"' in (path.parent / names[0]).read_text()
    assert '"m2"' in (path.parent / names[1]).read_text()


def test_configure_only_installed_tools(tmp_path):
    results = configure.configure(machine(tmp_path, installed={"codex"}), SERVER, "m", RAW)
    assert [(r.tool, r.status) for r in results] == [
        ("codex", "done"),
        ("opencode", "skipped"),
        ("goose", "skipped"),
        ("hermes", "skipped"),
        ("claude", "skipped"),
    ]


def test_configure_named_tool_even_if_not_found(tmp_path):
    results = configure.configure(machine(tmp_path, installed=()), SERVER, "m", RAW, ["goose"])
    assert [(r.tool, r.status) for r in results] == [("goose", "done")]


def test_configure_carries_on_past_a_file_that_is_not_utf8(tmp_path):
    m = machine(tmp_path)
    path = m.home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    old = 'model = "x"\n'.encode("utf-16")
    path.write_bytes(old)
    results = configure.configure(m, SERVER, "m", RAW)
    assert [r.status for r in results] == ["failed", "done", "done", "done", "done"]
    assert "UTF-8" in results[0].detail
    assert path.read_bytes() == old


def test_a_utf8_file_with_a_byte_order_mark_is_edited(tmp_path):
    """Windows PowerShell 5.1 writes one with ``-Encoding utf8``."""
    m = machine(tmp_path)
    path = m.home / ".hermes" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("providers:\n  other:\n    model: x\n", encoding="utf-8-sig")
    configure.hermes(m, SERVER, "m", RAW)
    assert set(hermes_doc(path.read_text(encoding="utf-8"))) == {"aidome", "other"}


def test_configure_reports_a_failure_and_carries_on(tmp_path):
    results = configure.configure(machine(tmp_path, opencode="1.0.0"), SERVER, "m", RAW)
    assert [r.status for r in results] == ["done", "failed", "done", "done", "done"]


# --- Claude Code -------------------------------------------------------------------


def test_claude_new_file(tmp_path):
    path = configure.claude(machine(tmp_path), SERVER, "m1", RAW)
    assert path == tmp_path / "home" / ".claude" / "settings.json"
    assert json.loads(path.read_text()) == {
        "apiKeyHelper": f"aidome-token --server {SERVER} --format raw",  # pragma: allowlist secret
        "env": {"ANTHROPIC_BASE_URL": "https://aidome.example.com"},
        "model": "m1",
    }
    assert backups(path) == []


def test_claude_keeps_other_settings_and_replaces_its_own(tmp_path):
    path = tmp_path / "home" / ".claude" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "theme": "dark",
                "apiKeyHelper": "old-helper",  # pragma: allowlist secret
                "env": {"ANTHROPIC_BASE_URL": "https://old.example.com", "FOO": "1"},
                "permissions": {"allow": ["Bash(ls)"]},
            }
        )
    )
    configure.claude(machine(tmp_path), SERVER, "m2", RAW)
    doc = json.loads(path.read_text())
    assert doc["theme"] == "dark"
    assert doc["permissions"] == {"allow": ["Bash(ls)"]}
    assert doc["env"] == {"ANTHROPIC_BASE_URL": SERVER, "FOO": "1"}
    assert doc["apiKeyHelper"].startswith("aidome-token ")
    assert doc["model"] == "m2"
    assert backups(path) == ["settings.json.aidome-backup-20261221-120000"]


def test_claude_config_dir_env(tmp_path):
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path / "work")}
    path = configure.claude(machine(tmp_path, env=env), SERVER, "m", RAW)
    assert path == tmp_path / "work" / "settings.json"


@pytest.mark.parametrize(
    ("windows", "expected"),
    [
        (False, f"aidome-token --server {SERVER} --scopes 'openid email' --format raw"),
        (True, f'aidome-token --server {SERVER} --scopes "openid email" --format raw'),
    ],
)
def test_claude_quotes_the_helper_for_the_shell_it_runs_in(tmp_path, windows, expected):
    args = ["--server", SERVER, "--scopes", "openid email", "--format", "raw"]
    path = configure.claude(machine(tmp_path, windows=windows), SERVER, "m", args)
    assert json.loads(path.read_text())["apiKeyHelper"] == expected


@pytest.mark.parametrize("old", ['{"theme": "dark", // mine\n}', "[]", '{"env": "x"}'])
def test_claude_refuses_a_file_it_cannot_edit(tmp_path, old):
    path = tmp_path / "home" / ".claude" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text(old)
    with pytest.raises(configure.SetupError):
        configure.claude(machine(tmp_path), SERVER, "m", RAW)
    assert path.read_text() == old
    assert backups(path) == []


# --- aidome-token setup --------------------------------------------------------------


def run_setup(tmp_path, argv, sign_in_code=0, **kw):
    calls = []

    def sign_in(args):
        calls.append(args)
        return sign_in_code

    out, err = io.StringIO(), io.StringIO()
    m = kw.pop("m", None) or machine(tmp_path, **kw)
    code = cli.setup_main(argv, sign_in, m, out, err)
    return code, calls, out.getvalue(), err.getvalue(), m


def test_setup_signs_in_first_then_writes_every_tool(tmp_path):
    code, calls, out, _, m = run_setup(tmp_path, ["--server", SERVER + "/", "--model", "m"])
    assert code == 0
    assert calls == [RAW]
    assert out.count(" ok ") == 5
    assert (m.home / ".codex" / "config.toml").exists()
    claude = json.loads((m.home / ".claude" / "settings.json").read_text())
    assert claude["apiKeyHelper"] == "aidome-token " + " ".join(RAW)  # pragma: allowlist secret


def test_setup_passes_issuer_client_id_and_scopes(tmp_path):
    argv = [
        "--server",
        SERVER,
        "--model",
        "m",
        "--issuer",
        "https://example.okta.com/oauth2/default",
        "--client-id",
        "abc",
        "--scopes",
        "openid offline_access aidome",
    ]
    code, calls, _, _, m = run_setup(tmp_path, argv)
    expected = [
        "--server",
        SERVER,
        "--issuer",
        "https://example.okta.com/oauth2/default",
        "--client-id",
        "abc",
        "--scopes",
        "openid offline_access aidome",
        "--format",
        "raw",
    ]
    assert code == 0
    assert calls == [expected]
    goose = json.loads((m.home / ".config/goose/custom_providers/aidome.json").read_text())
    assert goose["auth"]["args"] == expected


def test_setup_writes_nothing_when_sign_in_fails(tmp_path):
    code, _, out, err, m = run_setup(tmp_path, ["--server", SERVER, "--model", "m"], sign_in_code=1)
    assert code == 1
    assert "no tool was changed" in err
    assert out == ""
    assert not m.home.exists()


def test_setup_no_sign_in(tmp_path):
    code, calls, _, _, _ = run_setup(tmp_path, ["--server", SERVER, "--model", "m", "--no-sign-in"])
    assert (code, calls) == (0, [])


def test_setup_tool_filter(tmp_path):
    argv = ["--server", SERVER, "--model", "m", "--tool", "goose", "--tool", "hermes"]
    _, _, out, _, m = run_setup(tmp_path, argv)
    assert "codex" not in out
    assert not (m.home / ".codex").exists()
    assert (m.home / ".hermes" / "config.yaml").exists()


def test_setup_fails_when_nothing_is_installed(tmp_path):
    code, _, _, err, _ = run_setup(tmp_path, ["--server", SERVER, "--model", "m"], installed=())
    assert code == 1
    assert "no tool was set up" in err


def test_setup_exit_code_when_one_tool_fails(tmp_path):
    code, _, out, _, _ = run_setup(tmp_path, ["--server", SERVER, "--model", "m"], opencode="1.2.0")
    assert code == 1
    assert "!! opencode" in out


def test_setup_says_the_tools_need_the_google_secret(tmp_path):
    """Setting it only in this terminal leaves the tools without it."""
    name = "AIDOME_TOKEN_CLIENT_SECRET"
    basic = ["--server", SERVER, "--model", "m"]
    argv = [
        *basic,
        "--issuer",
        "https://accounts.google.com",
        "--client-id",
        "abc.apps.googleusercontent.com",
    ]
    for args, env in ((argv, {}), (argv, {name: "s"}), (basic, {name: "s"})):
        _, _, _, err, _ = run_setup(tmp_path, args, env=env)
        assert f"set {name} in your profile" in err
    _, _, _, err, _ = run_setup(tmp_path, basic)
    assert name not in err


def test_setup_refuses_plain_http(tmp_path):
    code, calls, _, err, _ = run_setup(
        tmp_path, ["--server", "http://aidome.example.com", "--model", "m"]
    )
    assert (code, calls) == (1, [])
    assert "https" in err


@pytest.mark.parametrize(
    "argv",
    [
        ["--model", "m"],
        ["--server", SERVER],
        ["--server", SERVER, "--model", "m", "--scopes", "openid"],
        ["--server", SERVER, "--model", "m", "--tool", "cline"],
    ],
)
def test_setup_usage_errors(tmp_path, argv):
    with pytest.raises(SystemExit) as exc:
        run_setup(tmp_path, argv)
    assert exc.value.code == 2


def test_main_dispatches_setup_and_keeps_the_token_off_stdout(tmp_path):
    """Through main(): sign-in fails at discovery, so nothing is written or printed."""

    def opener(request, timeout):
        raise urllib.error.URLError("no route")

    out, err = io.StringIO(), io.StringIO()
    m = machine(tmp_path)
    code = cli.main(
        ["setup", "--server", SERVER, "--model", "m"],
        opener=opener,
        stdout=out,
        stderr=err,
        machine=m,
        find_browser=lambda: None,
    )
    assert code == 1
    assert out.getvalue() == ""
    assert "no tool was changed" in err.getvalue()
    assert not m.home.exists()


def test_main_setup_signs_in_without_printing_or_writing_the_token(tmp_path):
    """A real (faked) Entra sign-in through main(): the token never reaches stdout or a file."""
    from test_cli import FakeApp, Opener, discovery, target

    out, err = io.StringIO(), io.StringIO()
    m = machine(tmp_path)
    code = cli.main(
        ["setup", "--server", SERVER, "--model", "m"],
        opener=Opener(discovery(target())),
        app_factory=lambda client_id, authority: FakeApp(client_id, authority=authority),
        stdout=out,
        stderr=err,
        machine=m,
        find_browser=lambda: None,
    )
    assert code == 0
    assert "enter ABCD" in err.getvalue()  # the device-code prompt reached the user
    assert "eyJ" not in out.getvalue()
    assert out.getvalue().count(" ok ") == 5
    written = [p for p in m.home.rglob("*") if p.is_file()]
    assert len(written) == 5
    assert not any("eyJ" in p.read_text() for p in written)


# --- the user's own subscription login ------------------------------------------------------


def test_codex_with_the_users_own_login(tmp_path):
    m = machine(tmp_path)
    configure.codex(m, SERVER, "m1", RAW)
    path = configure.codex(m, SERVER, "", RAW, own_login=True)
    doc = tomllib.loads(path.read_text())
    assert doc["model_provider"] == "aidome"
    assert "model" not in doc
    assert doc["model_providers"]["aidome"] == {
        "name": "AIdome",
        "base_url": "https://aidome.example.com/v1",
        "wire_api": "responses",
        "requires_openai_auth": True,
        "gateway_oauth": {
            "delivery": {"kind": "header", "name": "X-AIdome-Token"},
            "credential_export": {"command": "aidome-token", "args": RAW},
        },
    }
    # And back to the AIdome token as the only login.
    doc = tomllib.loads(configure.codex(m, SERVER, "m1", RAW).read_text())
    assert doc["model_providers"]["aidome"]["auth"] == {"command": "aidome-token", "args": RAW}
    assert "requires_openai_auth" not in doc["model_providers"]["aidome"]


OWN = ["--server", SERVER, "--own-login"]


def test_setup_own_login_sets_up_codex_and_claude(tmp_path):
    """The acceptance case: a clean computer, one command, no file edited by hand."""
    code, calls, out, err, m = run_setup(tmp_path, OWN)
    assert (code, calls) == (0, [RAW])  # the sign-in itself may ask the user
    assert out.count(" ok ") == 2 and "goose" not in out
    codex = tomllib.loads((m.home / ".codex" / "config.toml").read_text())
    assert "model" not in codex
    oauth = codex["model_providers"]["aidome"]["gateway_oauth"]
    assert oauth["credential_export"]["args"] == [*RAW, "--no-prompt"]
    assert json.loads((m.home / ".claude" / "settings.json").read_text()) == {
        "env": {"ANTHROPIC_BASE_URL": SERVER},
        "customHeadersHelper": f"aidome-token --server {SERVER} --format headers --no-prompt",
    }


def test_setup_own_login_skips_what_is_not_installed(tmp_path):
    code, _, out, _, m = run_setup(tmp_path, OWN, installed={"claude"})
    assert code == 0
    assert "-- codex" in out and "ok claude" in out
    assert not (m.home / ".codex").exists()


def test_setup_own_login_uses_the_model_for_claude_only(tmp_path):
    code, _, _, _, m = run_setup(tmp_path, [*OWN, "--model", "opus"])
    assert code == 0
    assert "model" not in tomllib.loads((m.home / ".codex" / "config.toml").read_text())
    assert json.loads((m.home / ".claude" / "settings.json").read_text())["model"] == "opus"


def test_setup_own_login_keeps_the_sign_in_flags(tmp_path):
    flags = ["--issuer", "https://id.example.com/realms/x", "--client-id", "abc"]
    flags += ["--scopes", "openid email"]
    _, _, _, _, m = run_setup(tmp_path, [*OWN, *flags])
    codex = tomllib.loads((m.home / ".codex" / "config.toml").read_text())
    args = codex["model_providers"]["aidome"]["gateway_oauth"]["credential_export"]["args"]
    assert args == ["--server", SERVER, *flags, "--format", "raw", "--no-prompt"]
    helper = json.loads((m.home / ".claude" / "settings.json").read_text())["customHeadersHelper"]
    assert shlex.split(helper) == [
        *["aidome-token", "--server", SERVER, *flags],
        *["--format", "headers", "--no-prompt"],
    ]


def test_setup_own_login_again_changes_nothing(tmp_path):
    m = machine(tmp_path)
    settings = m.home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    old = {"theme": "dark", "model": "opus", "env": {"FOO": "1"}, "hooks": {}}
    settings.write_text(json.dumps(old))
    _, _, out, _, _ = run_setup(tmp_path, OWN, m=m)
    assert f"the old file is now {settings}.aidome-backup-20261221-120000" in out
    first = settings.read_bytes()
    doc = json.loads(first)
    assert doc.pop("customHeadersHelper")
    assert doc.pop("env") == {"FOO": "1", "ANTHROPIC_BASE_URL": SERVER}
    assert doc == {"theme": "dark", "model": "opus", "hooks": {}}

    code, _, out, _, _ = run_setup(tmp_path, OWN, m=m)
    assert (code, out.count(" ok "), "old file" in out) == (0, 2, False)
    assert settings.read_bytes() == first
    assert backups(settings) == ["settings.json.aidome-backup-20261221-120000"]
    assert backups(m.home / ".codex" / "config.toml") == []


@pytest.mark.parametrize(
    ("old", "named"),
    [
        ({"apiKeyHelper": "mine"}, "apiKeyHelper"),  # pragma: allowlist secret
        ({"env": {"ANTHROPIC_AUTH_TOKEN": "x"}}, "env.ANTHROPIC_AUTH_TOKEN"),
        ({"env": {"ANTHROPIC_API_KEY": "x"}}, "env.ANTHROPIC_API_KEY"),  # pragma: allowlist secret
        ({"customHeadersHelper": "mine"}, "customHeadersHelper"),
    ],
)
def test_claude_own_login_leaves_other_credentials_to_the_user(tmp_path, old, named):
    """Claude Code would send them in place of the Claude login."""
    path = tmp_path / "home" / ".claude" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(old))
    code, _, out, _, _ = run_setup(tmp_path, OWN)
    assert code == 1
    assert "!! claude" in out and named in out and "ok codex" in out
    assert json.loads(path.read_text()) == old
    assert backups(path) == []


def test_setup_own_login_warns_about_a_credential_in_the_terminal(tmp_path):
    env = {"ANTHROPIC_API_KEY": "not-printed"}  # pragma: allowlist secret
    code, _, out, err, _ = run_setup(tmp_path, OWN, env=env)
    assert code == 0
    assert "ANTHROPIC_API_KEY is set" in err
    assert "not-printed" not in out + err


def test_claude_back_to_the_aidome_token_as_the_only_login(tmp_path):
    m = machine(tmp_path)
    configure.claude(m, SERVER, "", RAW, own_login=True)
    doc = json.loads(configure.claude(m, SERVER, "m1", RAW).read_text())
    assert "customHeadersHelper" not in doc
    assert doc["apiKeyHelper"].startswith("aidome-token ")


def test_the_written_command_survives_the_real_shell(tmp_path):
    """Through this system's own shell, as Claude Code runs it: cmd on Windows."""
    script = tmp_path / "a helper.py"
    script.write_text("import json, sys\nprint(json.dumps({'X-AIdome-Token': sys.argv[1:]}))\n")
    windows = sys.platform == "win32"
    args = ["--server", f"{SERVER}/a&b=c", "--scopes", "openid email", "--format", "raw"]
    path = configure.claude(machine(tmp_path, windows=windows), SERVER, "", args, own_login=True)
    command = json.loads(path.read_text())["customHeadersHelper"]
    argv = [sys.executable, str(script)]
    stand_in = subprocess.list2cmdline(argv) if windows else shlex.join(argv)
    done = subprocess.run(
        command.replace("aidome-token", stand_in, 1), shell=True, capture_output=True, check=True
    )
    assert json.loads(done.stdout) == {
        "X-AIdome-Token": ["headers" if a == "raw" else a for a in args]
    }


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_files_are_under_userprofile(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "Some User"))
    for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    m = configure.Machine.current()
    assert m.windows
    assert configure.codex(m, SERVER, "", RAW, own_login=True) == (
        tmp_path / "Some User" / ".codex" / "config.toml"
    )
    assert configure.claude(m, SERVER, "", RAW, own_login=True) == (
        tmp_path / "Some User" / ".claude" / "settings.json"
    )


@pytest.mark.parametrize("argv", [["--own-login", "--tool", "goose"], []])
def test_setup_refuses_flags_that_do_not_go_together(tmp_path, argv):
    with pytest.raises(SystemExit):
        run_setup(tmp_path, ["--server", SERVER, *argv])
