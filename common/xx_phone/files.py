# SPDX-License-Identifier: MPL-2.0
"""One way to replace a file the owner would miss.

A plain ``write_text`` empties the file first and fills it afterwards, so
a flat battery, a full disk or a killed app in between leaves nothing. A
temp file and a rename without an fsync is not enough either: the rename
can reach the disk before the bytes do. ``write_text_atomic`` and
``write_bytes_atomic`` leave either the whole old file or the whole new
one, whatever happens in between.

Pure module: no GTK. The calls wait for the disk, so anything large or
frequent belongs on a worker thread.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

#: Mode for files that did not exist yet; a replaced file keeps its own.
NEW_FILE_MODE = 0o600


def _sync_dir(folder: str) -> None:
    """Make the rename itself durable. Some filesystems refuse to fsync a
    directory; the file's own bytes are already safe by then."""
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_bytes_atomic(path: Path | str, data: bytes,
                       mode: int | None = None) -> None:
    """Replace *path* with *data*, or raise ``OSError`` and leave it as
    it was.

    A symlink is followed, so the link survives and its target changes.
    *mode* sets the permissions; without it an existing file keeps its
    own and a new one is private to the owner. The folder must exist.
    """
    target = os.path.realpath(path)
    folder, name = os.path.split(target)
    if mode is None:
        try:
            mode = stat.S_IMODE(os.stat(target).st_mode)
        except FileNotFoundError:
            mode = NEW_FILE_MODE
    # Hidden and ending in .tmp, so no app lists it as a note or a photo.
    # The name is cut short to stay inside the 255-byte limit.
    prefix = "." + os.fsencode(name)[:100].decode("utf-8", "ignore") + "."
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _sync_dir(folder)


def write_text_atomic(path: Path | str, text: str,
                      mode: int | None = None) -> None:
    """:func:`write_bytes_atomic` for UTF-8 text."""
    write_bytes_atomic(path, text.encode("utf-8"), mode)
