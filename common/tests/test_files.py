# SPDX-License-Identifier: MPL-2.0
"""Atomic file replacement: the old file survives every failure."""

import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from xx_phone import files  # noqa: E402


def mode_of(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_new_file_is_private_and_complete(tmp_path):
    target = tmp_path / "a.json"
    files.write_text_atomic(target, "caf\u00e9\n")
    assert target.read_text(encoding="utf-8") == "caf\u00e9\n"
    assert mode_of(target) == 0o600
    assert os.listdir(tmp_path) == ["a.json"]


def test_replacing_keeps_the_mode_unless_told(tmp_path):
    target = tmp_path / "a.md"
    target.write_text("old")
    target.chmod(0o644)
    files.write_text_atomic(target, "new")
    assert (target.read_text(), mode_of(target)) == ("new", 0o644)
    files.write_bytes_atomic(target, b"newer", mode=0o600)
    assert (target.read_bytes(), mode_of(target)) == (b"newer", 0o600)


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_failure_leaves_the_old_file_and_no_litter(
        tmp_path, monkeypatch, step):
    target = tmp_path / "a.md"
    target.write_text("old")

    def _full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files.os, step, _full)
    with pytest.raises(OSError):
        files.write_text_atomic(target, "new")
    assert target.read_text() == "old"
    assert os.listdir(tmp_path) == ["a.md"]


def test_bytes_reach_the_disk_before_the_rename(tmp_path, monkeypatch):
    steps = []
    fsync, replace = os.fsync, os.replace
    monkeypatch.setattr(
        files.os, "fsync", lambda fd: (steps.append("fsync"), fsync(fd)))
    monkeypatch.setattr(
        files.os, "replace",
        lambda a, b: (steps.append("replace"), replace(a, b)))
    files.write_text_atomic(tmp_path / "a", "x")
    assert steps == ["fsync", "replace", "fsync"]


def test_symlink_survives(tmp_path):
    real = tmp_path / "real.json"
    real.write_text("old")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    files.write_text_atomic(link, "new")
    assert link.is_symlink() and real.read_text() == "new"


def test_long_names_fit(tmp_path):
    target = tmp_path / ("\u00e9" * 124 + ".md")
    files.write_text_atomic(target, "x")
    assert target.read_text() == "x"
