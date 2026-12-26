# SPDX-License-Identifier: MPL-2.0
"""The editor's writes: in order, retried, and never silently lost."""
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("gi")

from xx_note.ui.editor import EditorPage  # noqa: E402


class Loop:
    """Main loop stand-in: idle calls queue up, timers wait for fire()."""

    def __init__(self):
        self.idle, self.timers = [], []

    def idle_add(self, fn, *args):
        self.idle.append((fn, args))

    def timeout_add(self, _ms, fn):
        self.timers.append(fn)
        return len(self.timers)

    def source_remove(self, _id):
        pass

    def settle(self, page):
        while page._writes:
            page._writer.submit(lambda: None).result(5)
            while self.idle:
                fn, args = self.idle.pop(0)
                fn(*args)

    def fire(self):
        timers, self.timers = self.timers, []
        for fn in timers:
            fn()


class Vault:
    def __init__(self):
        self.files = {"a.md": "---\ntitle: A\n---\nold"}
        self.fail = False

    def read(self, name):
        return self.files.get(name)

    def write(self, name, text):
        if self.fail:
            raise OSError(28, "No space left on device")
        self.files[name] = text


class Label:
    text, visible = "", False

    def set_text(self, text):
        self.text = text

    def set_visible(self, on):
        self.visible = on


@pytest.fixture
def page():
    page = EditorPage.__new__(EditorPage)
    page._GLib = Loop()
    page._writer = ThreadPoolExecutor(1)
    page._writes = page._retry_timer = page._save_number = 0
    page._unsaved, page._latest = {}, {}
    page._vault, page._file_name = Vault(), "a.md"
    page._on_saved = None
    page.problem = Label()
    yield page
    page._writer.shutdown()


def save(page, body):
    page._submit_save(page._vault, "a.md", "A", body)


def test_writes_land_in_order(page):
    for n in range(20):
        save(page, f"body {n}")
    page._GLib.settle(page)
    assert page._vault.files["a.md"].endswith("body 19")


def test_failed_write_says_so_and_is_retried(page):
    page._vault.fail = True
    save(page, "precious")
    page._GLib.settle(page)
    assert page.problem.visible
    assert page.problem.text.startswith("Not saved: no space left")
    assert page._unsaved == {"a.md": ("A", "precious")}
    page._vault.fail = False
    page._GLib.fire()
    page._GLib.settle(page)
    assert page._vault.files["a.md"].endswith("precious")
    assert not page.problem.visible
    assert page._unsaved == {}


def test_late_failure_never_overwrites_a_newer_save(page):
    page._vault.fail = True
    save(page, "older")
    page._writer.submit(lambda: None).result(5)
    page._vault.fail = False
    save(page, "newer")
    page._GLib.settle(page)
    page._GLib.fire()
    page._GLib.settle(page)
    assert page._vault.files["a.md"].endswith("newer")
    assert page._unsaved == {}


def test_opening_waits_for_the_write(page):
    seen = []
    page.when_written(lambda: seen.append("now"))
    assert seen == ["now"]
    save(page, "fresh")
    page.when_written(lambda: seen.append(page._vault.files["a.md"][-5:]))
    page._GLib.settle(page)
    assert seen == ["now", "fresh"]


def test_moved_note_is_told(page):
    del page._vault.files["a.md"]
    save(page, "text")
    page._GLib.settle(page)
    assert "moved or deleted" in page.problem.text
