# SPDX-License-Identifier: MPL-2.0
"""How many texts a body takes, and when the thread page says so."""

import pytest

from txxt.compose import COUNTER_REMAINING, counter_text, sms_parts


@pytest.mark.parametrize("body, expected", [
    ("", (1, 160)),
    ("a" * 160, (1, 0)),
    ("a" * 161, (2, 145)),
    ("a" * 306, (2, 0)),
    ("a" * 307, (3, 152)),
    # The extension table costs two each.
    ("€" * 80, (1, 0)),
    ("€" * 81, (2, 143)),
    # Outside the GSM alphabet everything is 16-bit.
    ("я" * 70, (1, 0)),
    ("я" * 71, (2, 63)),
    ("a" * 70 + "’", (2, 63)),
    ("😀" * 35, (1, 0)),
    ("é" * 160, (1, 0)),
])
def test_parts_and_room_left(body, expected):
    assert sms_parts(body) == expected


def test_a_pair_is_never_split_between_parts():
    # 152 + a two-septet character does not fit in 153.
    assert sms_parts("a" * 152 + "€" + "a" * 100) == (2, 153 - 102)
    # 33 emoji are 66 of 67 units: the 34th starts the next part.
    assert sms_parts("😀" * 36) == (2, 67 - 6)


def test_counter_is_quiet_until_it_matters():
    quiet = 160 - COUNTER_REMAINING - 1
    assert counter_text("") == ""
    assert counter_text("a" * quiet) == ""
    assert counter_text("a" * (quiet + 1)) == "1 text · 20 left"
    assert counter_text("a" * 200) == "2 texts · 106 left"


def test_counter_ignores_the_spaces_that_are_not_sent():
    assert counter_text("a" * 139 + " " * 30) == ""
