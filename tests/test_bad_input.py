"""Imperfect input ends in one line that names the problem, never a traceback or contact data."""

import os
import shutil
import struct
import zipfile
from pathlib import Path

import pytest

from tigra import cli

EXPORT = Path(__file__).parent / "fixtures" / "export"
UNREADABLE = pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs POSIX permissions and a non-root user"
)


def _copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(EXPORT, tmp_path / "exp"))


def _archive(tmp_path: Path, compression: int = zipfile.ZIP_DEFLATED) -> Path:
    target = tmp_path / "export.zip"
    with zipfile.ZipFile(target, "w", compression) as z:
        for f in sorted(EXPORT.iterdir()):
            z.write(f, f.name)
    return target


def _fails(capsys, tmp_path: Path, args: list, expected: str) -> None:
    out = tmp_path / "out"
    assert cli.main(["build", *map(str, args), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("tigra: ") and err.count("\n") == 1, err
    assert expected in err
    for contact_data in ("Test Person", "test-person", "@"):
        assert contact_data not in err
    assert not out.exists()


@pytest.mark.parametrize(
    "name,row",
    [
        ("Connections.csv", "Test,Person\n"),
        ("messages.csv", '"c9","","Test Person01"\n'),
        ("Invitations.csv", "Test Owner,Test Person02\n"),
        ("Positions.csv", "Tidewell\n"),
        ("Company Follows.csv", "Bramble\n"),
    ],
)
def test_truncated_row_is_loaded_with_empty_fields(tmp_path, name, row):
    d = _copy(tmp_path)
    with (d / name).open("a", encoding="utf-8") as f:
        f.write("\n" + row)
    assert cli.main(["build", str(d), "--out", str(tmp_path / "out")]) == 0


def test_truncated_profile_row(tmp_path):
    d = _copy(tmp_path)
    (d / "Profile.csv").write_text("First Name,Last Name,Headline\nTest\n", encoding="utf-8")
    assert cli.main(["build", str(d), "--out", str(tmp_path / "out")]) == 0


def test_aliases_row_without_second_column_is_skipped(tmp_path):
    aliases = tmp_path / "aliases.csv"
    aliases.write_text("variant,canonical\nTidewell Corp\n", encoding="utf-8")
    assert cli.main(["build", str(EXPORT), "--aliases", str(aliases), "--out", str(tmp_path / "out")]) == 0


@pytest.mark.parametrize("compression", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_damaged_zip_member(tmp_path, capsys, compression):
    archive = _archive(tmp_path, compression)
    with zipfile.ZipFile(archive) as z:
        offset = z.getinfo("Connections.csv").header_offset
    data = bytearray(archive.read_bytes())
    name_len, extra_len = struct.unpack_from("<HH", data, offset + 26)
    data[offset + 30 + name_len + extra_len] = 0xFF
    archive.write_bytes(bytes(data))
    _fails(capsys, tmp_path, [archive], "is damaged")


def test_damaged_zip_directory(tmp_path, capsys):
    archive = _archive(tmp_path)
    archive.write_bytes(archive.read_bytes().replace(b"PK\x01\x02", b"PK\x00\x00"))
    out = tmp_path / "out"
    assert cli.main(["build", str(archive), "--out", str(out)]) == 2
    err = capsys.readouterr().err  # which of the two depends on how much zipfile.is_zipfile checks
    assert "is neither a ZIP file nor a folder" in err or "is damaged;" in err
    assert not out.exists()


def test_password_protected_zip(tmp_path, capsys):
    archive = _archive(tmp_path)
    data = bytearray(archive.read_bytes())
    for signature, flag_offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        at = data.find(signature)
        while at != -1:
            data[at + flag_offset] |= 1  # the "encrypted" bit
            at = data.find(signature, at + 4)
    archive.write_bytes(bytes(data))
    _fails(capsys, tmp_path, [archive], "is password-protected")


@UNREADABLE
@pytest.mark.parametrize("kind", ["zip", "folder"])
def test_unreadable_export(tmp_path, capsys, kind):
    if kind == "zip":
        target = locked = _archive(tmp_path)
    else:
        target = _copy(tmp_path)
        locked = target / "Connections.csv"
    locked.chmod(0)
    _fails(capsys, tmp_path, [target], "Permission denied")


def test_db_in_a_missing_folder(tmp_path, capsys):
    _fails(capsys, tmp_path, [EXPORT, "--db", tmp_path / "no" / "such" / "x.db"], "cannot create the database")


def test_export_file_that_is_not_utf8(tmp_path, capsys):
    d = _copy(tmp_path)
    (d / "messages.csv").write_bytes(b"CONVERSATION ID,FROM\n1,\xff\xfe\n")
    _fails(capsys, tmp_path, [d], "messages.csv is not UTF-8")


def test_aliases_file_that_is_not_utf8(tmp_path, capsys):
    aliases = tmp_path / "aliases.csv"
    aliases.write_bytes(b"variant,canonical\n\xff,x\n")
    _fails(capsys, tmp_path, [EXPORT, "--aliases", aliases], "aliases.csv is not UTF-8")


def test_programming_errors_still_raise(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("bug")

    monkeypatch.setattr(cli, "build_model", broken)
    with pytest.raises(RuntimeError, match="bug"):
        cli.main(["build", str(EXPORT), "--out", str(tmp_path / "out")])
