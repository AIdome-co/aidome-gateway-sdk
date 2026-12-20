import io
import os
import stat

from aidome_token import cli


class Persistence:
    def __init__(self, location):
        self.location = location

    def save(self, content):
        with open(self.location, "w") as fh:
            fh.write(content)

    def load(self):
        with open(self.location) as fh:
            return fh.read()


class NoKeyring:
    def __init__(self, location):
        raise ImportError("No module named 'gi'")


class Extensions:
    def __init__(self, encrypted):
        self.encrypted = encrypted
        self.FilePersistence = Persistence

    def build_encrypted_persistence(self, location):
        return self.encrypted(location)

    def PersistedTokenCache(self, persistence):
        return ("cache", persistence)


def test_the_os_keyring_is_used_when_there_is_one(tmp_path):
    path = str(tmp_path / "c" / "cache.bin")
    err = io.StringIO()

    kind, persistence = cli.build_token_cache(path, err, Extensions(Persistence))

    assert kind == "cache" and isinstance(persistence, Persistence)
    assert err.getvalue() == ""


def test_without_a_keyring_the_cache_is_a_file_only_its_owner_can_read(tmp_path):
    path = str(tmp_path / "c" / "cache.bin")
    err = io.StringIO()

    _kind, persistence = cli.build_token_cache(path, err, Extensions(NoKeyring))

    assert isinstance(persistence, Persistence)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700
    assert "no OS keyring" in err.getvalue()


def test_the_cache_lives_under_the_user_cache_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert cli.default_cache_path() == str(tmp_path / "aidome-token" / "msal_token_cache.bin")
