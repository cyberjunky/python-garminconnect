"""Security regression tests for token-store file permissions.

Guards against GHSA-wjhr-76vg-2hvc: ``Client.dump()`` must write the token
file (which holds the DI refresh token) owner-only (0o600) inside an
owner-only directory (0o700), regardless of the process umask, so it can't be
left world-readable on a shared host.

POSIX-only — file mode bits are not meaningful on Windows.
"""

import os
import stat
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from garminconnect.client import Client

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes only")


def _make_client() -> Client:
    c = Client()
    c.di_token = "ACCESS_TOKEN_EXAMPLE"
    c.di_refresh_token = "REFRESH_TOKEN_EXAMPLE"
    c.di_client_id = "CLIENT_ID_EXAMPLE"
    return c


def _mode(path) -> int:
    return stat.S_IMODE(Path(path).stat().st_mode)


def test_dump_creates_owner_only_token_file(tmp_path):
    """Under a permissive umask the token file must still be 0o600."""
    old_umask = os.umask(0o022)
    try:
        token_dir = tmp_path / "tokens"
        _make_client().dump(str(token_dir))
        token_file = token_dir / "garmin_tokens.json"

        assert _mode(token_file) == 0o600, oct(_mode(token_file))
        assert _mode(token_dir) == 0o700, oct(_mode(token_dir))
        # World/group bits must be clear
        assert not (_mode(token_file) & (stat.S_IRWXG | stat.S_IRWXO))
        assert not (_mode(token_dir) & (stat.S_IRWXG | stat.S_IRWXO))
    finally:
        os.umask(old_umask)


def test_dump_tightens_preexisting_loose_permissions(tmp_path):
    """A pre-existing world-readable dir/file is tightened on dump."""
    old_umask = os.umask(0o022)
    try:
        token_dir = tmp_path / "tokens"
        token_dir.mkdir(mode=0o755)
        token_file = token_dir / "garmin_tokens.json"
        token_file.write_text("{}")
        token_file.chmod(0o644)

        _make_client().dump(str(token_dir))

        assert _mode(token_file) == 0o600, oct(_mode(token_file))
        assert _mode(token_dir) == 0o700, oct(_mode(token_dir))
    finally:
        os.umask(old_umask)


@pytest.mark.parametrize("filename", ["garmin_tokens.json", "garmin_tokens.JSON"])
def test_dump_explicit_json_path(tmp_path, filename):
    """A direct ``*.json`` path is also written owner-only."""
    old_umask = os.umask(0o022)
    try:
        token_file = tmp_path / "store" / filename
        _make_client().dump(str(token_file))
        assert _mode(token_file) == 0o600, oct(_mode(token_file))
    finally:
        os.umask(old_umask)


def test_dump_uses_atomic_replace(tmp_path):
    """dump() must write a sibling temp file and os.replace() it into place.

    A concurrent reader must never observe a truncated token file.
    """
    token_dir = tmp_path / "tokens"
    token_file = token_dir / "garmin_tokens.json"
    c = _make_client()

    replaced = {}
    original_replace = os.replace

    def tracking_replace(src, dst):
        replaced["src"] = Path(src).name
        replaced["dst"] = Path(dst).name
        original_replace(src, dst)

    with patch("garminconnect.client.os.replace", side_effect=tracking_replace):
        c.dump(str(token_dir))

    src = replaced.get("src", "")
    assert src.startswith(".garmin_tokens.json.") and src.endswith(".tmp"), src
    assert replaced.get("dst") == "garmin_tokens.json"
    assert not list(token_dir.glob("*.tmp"))
    assert token_file.exists()
    loaded = Client()
    loaded.load(str(token_file))
    assert loaded.di_token == "ACCESS_TOKEN_EXAMPLE"
    assert loaded.di_refresh_token == "REFRESH_TOKEN_EXAMPLE"


def test_dump_leaves_original_intact_on_write_failure(tmp_path):
    """If the temp-file write fails, the existing token file must not be touched."""
    token_dir = tmp_path / "tokens"
    token_file = token_dir / "garmin_tokens.json"
    token_dir.mkdir(mode=0o700)
    token_file.write_text('{"di_token": "original"}')
    token_file.chmod(0o600)

    c = _make_client()

    with (
        patch(
            "garminconnect.client.os.open", side_effect=OSError("disk full")
        ) as mock_open,
        pytest.raises(OSError, match="disk full"),
    ):
        c.dump(str(token_dir))

    mock_open.assert_called_once()
    assert token_file.read_text() == '{"di_token": "original"}'
    assert not list(token_dir.glob("*.tmp"))


def test_dump_does_not_reuse_predictable_tmp_name(tmp_path):
    """A file pre-planted at the historical predictable ``*.tmp`` name must
    never be reused as the write target: reusing a pre-existing inode lets
    whoever holds a descriptor on it observe the token payload once dump()
    writes through it.
    """
    token_dir = tmp_path / "tokens"
    token_dir.mkdir(mode=0o700)
    planted = token_dir / "garmin_tokens.json.tmp"
    planted.write_text("PLANTED")
    fd = os.open(planted, os.O_RDONLY)
    try:
        _make_client().dump(str(token_dir))

        # The pre-planted file is left completely untouched.
        assert planted.read_text() == "PLANTED"
        # The real token file was written correctly, through a different name.
        loaded = Client()
        loaded.load(str(token_dir / "garmin_tokens.json"))
        assert loaded.di_refresh_token == "REFRESH_TOKEN_EXAMPLE"
        # No leftover new-style temp file (the planted file above is
        # intentionally excluded from this check; it's untouched, not ours).
        assert not list(token_dir.glob(".*.tmp"))
    finally:
        os.close(fd)


@pytest.mark.parametrize("name", ["tokens.json", ""], ids=["file", "directory"])
def test_dump_keeps_mode_of_directory_with_other_content(tmp_path, name):
    """A project or home directory must not become owner-only."""
    shared = tmp_path / "project"
    shared.mkdir()
    shared.chmod(0o755)
    (shared / "app.py").write_text("x")

    _make_client().dump(str(shared / name))

    assert _mode(shared) == 0o755, oct(_mode(shared))
    token_file = shared / (name or "garmin_tokens.json")
    assert _mode(token_file) == 0o600, oct(_mode(token_file))


def test_dump_keeps_mode_of_empty_sticky_directory(tmp_path):
    """/tmp in a fresh container is empty but still shared."""
    shared = tmp_path / "tmp"
    shared.mkdir()
    shared.chmod(0o1777)
    _make_client().dump(str(shared / "tokens.json"))
    assert _mode(shared) == 0o1777, oct(_mode(shared))
    assert _mode(shared / "tokens.json") == 0o600


def test_dump_tightens_directory_with_only_token_files(tmp_path):
    """Leftovers of older versions and interrupted writes are ours too."""
    token_dir = tmp_path / "tokens"
    token_dir.mkdir()
    token_dir.chmod(0o755)
    for name in ("oauth1_token.json", ".garmin_tokens.json.ab12.tmp"):
        (token_dir / name).write_text("{}")
    _make_client().dump(str(token_dir))
    assert _mode(token_dir) == 0o700, oct(_mode(token_dir))


def test_dump_other_name_next_to_default_token_file(tmp_path):
    """garmin_tokens.json is a token file whatever the target is called."""
    token_dir = tmp_path / "tokens"
    token_dir.mkdir()
    token_dir.chmod(0o755)
    (token_dir / "garmin_tokens.json").write_text("{}")
    _make_client().dump(str(token_dir / "backup.json"))
    assert _mode(token_dir) == 0o700, oct(_mode(token_dir))


@pytest.mark.parametrize(
    ("mode", "warns"),
    [(0o777, True), (0o1777, False), (0o775, False), (0o755, False)],
    ids=["world-writable", "sticky", "group-writable", "normal"],
)
def test_dump_warns_when_others_can_replace_the_token_file(tmp_path, mode, warns):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "app.py").write_text("x")
    shared.chmod(mode)
    with patch("garminconnect.client.tokens._LOGGER.warning") as warning:
        _make_client().dump(str(shared / "tokens.json"))
    assert _mode(shared) == mode
    assert warning.called is warns
