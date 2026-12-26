# SPDX-License-Identifier: MPL-2.0
"""The notification shade's rows, kept across a restart of the shell.

One JSON file (0600) under ``~/.local/state/xx-wm/``: at most ``MAX_ROWS``
rows, none older than ``notification_history_hours``. 0 hours keeps nothing
and removes the file. The idea and the bounds (100 rows, 24 h) are
Omamobile's; the code is not.

Writes happen on a short-lived thread, at most one per ``WRITE_DELAY_S``, so
a burst of notifications costs one flash write and never the main loop.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from shell_log import get_logger

log = get_logger('notification_history')

MAX_ROWS = 100
WRITE_DELAY_S = 2.0
# Restored rows get ids of their own: the daemon counts from 1 again after a
# restart, and never hands out ids from 1.9e9 up (notif_daemon._is_reserved;
# the shell's SMS rows start at that floor).
RESTORED_ID_FLOOR = 2_000_000_000
_TEXT_KEYS = ('app_name', 'summary', 'body', 'desktop_entry')


def default_path() -> Path:
    base = (os.environ.get('XDG_STATE_HOME')
            or Path.home() / '.local' / 'state')
    return Path(base) / 'xx-wm' / 'notifications.json'


def keeps(notif: object, internal_ids: Iterable[int] = ()) -> bool:
    """Whether a row may be written: not the shell's own state rows, not a
    resident row, and nothing its sender called transient."""
    hints = getattr(notif, 'hints', None) or {}
    if getattr(notif, 'id', None) in internal_ids:
        return False
    return not (hints.get('resident') or hints.get('transient'))


def to_records(notifs: Iterable, hours: int, now: float,
               internal_ids: Iterable[int] = ()) -> list[dict]:
    """Newest first, as the shade holds them. Actions are left out: the app
    that would answer them is not listening for an old id."""
    oldest = now - hours * 3600
    records = []
    for notif in notifs:
        when = notif.timestamp.timestamp()
        if when < oldest or not keeps(notif, internal_ids):
            continue
        record = {key: str(getattr(notif, key, '') or '')
                  for key in _TEXT_KEYS}
        record['time'] = when
        records.append(record)
        if len(records) >= MAX_ROWS:
            break
    return records


def parse(text: str, hours: int, now: float) -> list[dict]:
    """The usable records of a stored file; anything malformed is skipped.
    A time in the future (the clock was wrong) counts as now."""
    try:
        raw = json.loads(text)
    except ValueError:
        return []
    rows = raw.get('rows') if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return []
    oldest = now - hours * 3600
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        when = row.get('time')
        if isinstance(when, bool) or not isinstance(when, (int, float)):
            continue
        if not when >= oldest:  # also drops NaN
            continue
        if not all(isinstance(row.get(key, ''), str) for key in _TEXT_KEYS):
            continue
        record = {key: row.get(key, '') for key in _TEXT_KEYS}
        record['time'] = min(float(when), now)
        out.append(record)
        if len(out) >= MAX_ROWS:
            break
    return out


class NotificationHistory:
    def __init__(self, path: Path | None = None,
                 delay: float = WRITE_DELAY_S) -> None:
        self._path = path or default_path()
        self._delay = delay
        self._lock = threading.Lock()
        self._pending: list[dict] | None = None
        self._thread: threading.Thread | None = None
        self._hurry = threading.Event()

    def load(self, hours: int) -> list[dict]:
        if hours <= 0:
            self.save([])
            return []
        try:
            text = self._path.read_text(encoding='utf-8')
        except (OSError, ValueError):
            return []
        return parse(text, hours, time.time())

    def save(self, records: list[dict]) -> None:
        """Queue the rows; the last call within the delay wins."""
        with self._lock:
            self._pending = records
            if self._thread is not None:
                return
            self._hurry.clear()
            self._thread = threading.Thread(
                target=self._writer, name='notification-history', daemon=True)
            thread = self._thread
        thread.start()

    def flush(self, timeout: float = 2.0) -> None:
        """Write what is queued now (shutdown)."""
        with self._lock:
            thread = self._thread
        self._hurry.set()
        if thread is not None:
            thread.join(timeout)

    def _writer(self) -> None:
        while True:
            self._hurry.wait(self._delay)
            with self._lock:
                records, self._pending = self._pending, None
                if records is None:
                    self._thread = None
                    return
            try:
                self._write(records)
            except OSError as exc:
                log.warning('notification history not written: %s', exc)

    def _write(self, records: list[dict]) -> None:
        if not records:
            self._path.unlink(missing_ok=True)
            return
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self._path.with_name(self._path.name + '.tmp')
        # 0600 from the first byte: these are people's messages.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                json.dump({'version': 1, 'rows': records}, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self._path)
        finally:
            tmp.unlink(missing_ok=True)


def restored_time(record: dict) -> datetime:
    return datetime.fromtimestamp(record['time'])
