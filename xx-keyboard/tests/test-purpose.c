/*
 * Copyright (C) 2026 The XX-Phone Developers
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Tests for the text-input purpose mapping (pos-purpose.h): which
 * layout, layer and bottom-row keys a purpose and hint get, and when
 * text counts as sensitive. Headless on purpose: the helpers are pure,
 * so this runs in plain `meson test` with no display.
 */

#include "pos-purpose.h"
#include "pos-enum-types.h"

#include <glib-object.h>


/* zwp_text_input_v3 / zwp_input_method_v2 content_hint bit values */
static void
test_hint_values_match_protocol (void)
{
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_NONE, ==, 0x0);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_COMPLETION, ==, 0x1);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_SPELLCHECK, ==, 0x2);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_AUTO_CAPITALIZATION, ==, 0x4);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_LOWERCASE, ==, 0x8);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_UPPERCASE, ==, 0x10);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_TITLECASE, ==, 0x20);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_HIDDEN_TEXT, ==, 0x40);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_SENSITIVE_DATA, ==, 0x80);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_LATIN, ==, 0x100);
  g_assert_cmpuint (POS_INPUT_METHOD_HINT_MULTILINE, ==, 0x200);

  /* The "hint" property holds a combination, so it must be a flags type */
  g_assert_true (G_TYPE_IS_FLAGS (POS_TYPE_INPUT_METHOD_HINT));
  g_assert_true (G_TYPE_IS_ENUM (POS_TYPE_INPUT_METHOD_PURPOSE));
}


/* zwp_text_input_v3 content_purpose values */
static void
test_purpose_values_match_protocol (void)
{
  g_assert_cmpuint (POS_INPUT_METHOD_PURPOSE_NORMAL, ==, 0);
  g_assert_cmpuint (POS_INPUT_METHOD_PURPOSE_DIGITS, ==, 2);
  g_assert_cmpuint (POS_INPUT_METHOD_PURPOSE_PHONE, ==, 4);
  g_assert_cmpuint (POS_INPUT_METHOD_PURPOSE_URL, ==, 5);
  g_assert_cmpuint (POS_INPUT_METHOD_PURPOSE_EMAIL, ==, 6);
  g_assert_cmpuint (POS_INPUT_METHOD_PURPOSE_PASSWORD, ==, 8);
  g_assert_cmpuint (POS_INPUT_METHOD_PURPOSE_PIN, ==, 9);
  g_assert_cmpuint (POS_INPUT_METHOD_PURPOSE_TERMINAL, ==, 13);
}


static void
test_info_text (void)
{
  PosPurposeInfo info;
  PosInputMethodPurpose text[] = {
    POS_INPUT_METHOD_PURPOSE_NORMAL,
    POS_INPUT_METHOD_PURPOSE_ALPHA,
    POS_INPUT_METHOD_PURPOSE_NAME,
  };

  for (guint i = 0; i < G_N_ELEMENTS (text); i++) {
    pos_purpose_get_info (text[i], POS_INPUT_METHOD_HINT_NONE, &info);
    g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_LAYOUT);
    g_assert_cmpint (info.layer, ==, POS_OSK_WIDGET_LAYER_NORMAL);
    g_assert_cmpint (info.keys, ==, POS_PURPOSE_KEYS_TEXT);
    g_assert_false (info.sensitive);
    g_assert_true (info.glide);
  }

  /* Only free text is completed */
  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_NORMAL, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_true (info.complete);
  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_NAME, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_false (info.complete);

  /* Hints that don't concern us change nothing */
  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_NORMAL,
                        POS_INPUT_METHOD_HINT_COMPLETION | POS_INPUT_METHOD_HINT_SPELLCHECK |
                        POS_INPUT_METHOD_HINT_MULTILINE, &info);
  g_assert_cmpint (info.keys, ==, POS_PURPOSE_KEYS_TEXT);
  g_assert_true (info.complete);
  g_assert_true (info.glide);

  /* An unknown (newer) purpose is text */
  pos_purpose_get_info (99, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_LAYOUT);
  g_assert_cmpint (info.keys, ==, POS_PURPOSE_KEYS_TEXT);
}


static void
test_info_email_url (void)
{
  PosPurposeInfo info;

  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_EMAIL, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_LAYOUT);
  g_assert_cmpint (info.layer, ==, POS_OSK_WIDGET_LAYER_NORMAL);
  g_assert_cmpint (info.keys, ==, POS_PURPOSE_KEYS_EMAIL);
  g_assert_false (info.complete);
  g_assert_false (info.sensitive);

  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_URL, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_LAYOUT);
  g_assert_cmpint (info.keys, ==, POS_PURPOSE_KEYS_URL);
  g_assert_false (info.complete);
}


static void
test_info_keypad (void)
{
  PosPurposeInfo info;

  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_NUMBER, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_KEYPAD);
  g_assert_true (info.keypad_decimal);
  g_assert_false (info.keypad_symbols);
  g_assert_false (info.keypad_letters);
  g_assert_false (info.glide);
  g_assert_false (info.complete);

  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_DIGITS, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_KEYPAD);
  g_assert_false (info.keypad_decimal);
  g_assert_false (info.keypad_symbols);
  g_assert_false (info.keypad_letters);

  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_PHONE, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_KEYPAD);
  g_assert_false (info.keypad_decimal);
  g_assert_true (info.keypad_symbols);
  g_assert_true (info.keypad_letters);
  g_assert_false (info.sensitive);

  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_PIN, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_KEYPAD);
  g_assert_false (info.keypad_decimal);
  g_assert_false (info.keypad_symbols);
  g_assert_true (info.keypad_letters);
  g_assert_true (info.sensitive);
}


static void
test_info_terminal_date (void)
{
  PosPurposeInfo info;

  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_TERMINAL, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_TERMINAL);
  g_assert_cmpint (info.layer, ==, POS_OSK_WIDGET_LAYER_NORMAL);
  g_assert_false (info.complete);

  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_DATE, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_LAYOUT);
  g_assert_cmpint (info.layer, ==, POS_OSK_WIDGET_LAYER_SYMBOLS);
  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_TIME, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.layer, ==, POS_OSK_WIDGET_LAYER_SYMBOLS);
  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_DATETIME, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.layer, ==, POS_OSK_WIDGET_LAYER_SYMBOLS);
}


static void
test_sensitive (void)
{
  PosPurposeInfo info;

  g_assert_true (pos_purpose_is_sensitive (POS_INPUT_METHOD_PURPOSE_PASSWORD,
                                           POS_INPUT_METHOD_HINT_NONE));
  g_assert_true (pos_purpose_is_sensitive (POS_INPUT_METHOD_PURPOSE_PIN,
                                           POS_INPUT_METHOD_HINT_NONE));
  g_assert_false (pos_purpose_is_sensitive (POS_INPUT_METHOD_PURPOSE_NORMAL,
                                            POS_INPUT_METHOD_HINT_NONE));
  g_assert_true (pos_purpose_is_sensitive (POS_INPUT_METHOD_PURPOSE_NORMAL,
                                           POS_INPUT_METHOD_HINT_SENSITIVE_DATA));
  g_assert_true (pos_purpose_is_sensitive (POS_INPUT_METHOD_PURPOSE_NORMAL,
                                           POS_INPUT_METHOD_HINT_HIDDEN_TEXT));
  /* What GTK sends for an invisible GtkEntry */
  g_assert_true (pos_purpose_is_sensitive (POS_INPUT_METHOD_PURPOSE_NORMAL,
                                           POS_INPUT_METHOD_HINT_HIDDEN_TEXT |
                                           POS_INPUT_METHOD_HINT_SENSITIVE_DATA));
  g_assert_false (pos_purpose_is_sensitive (POS_INPUT_METHOD_PURPOSE_NORMAL,
                                            POS_INPUT_METHOD_HINT_COMPLETION |
                                            POS_INPUT_METHOD_HINT_LATIN));

  /* Password: the text layout, nothing completed, learnt or glided */
  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_PASSWORD, POS_INPUT_METHOD_HINT_NONE, &info);
  g_assert_cmpint (info.surface, ==, POS_PURPOSE_SURFACE_LAYOUT);
  g_assert_cmpint (info.keys, ==, POS_PURPOSE_KEYS_TEXT);
  g_assert_true (info.sensitive);
  g_assert_false (info.complete);
  g_assert_false (info.glide);

  /* The hint wins over a purpose that would complete */
  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_NORMAL,
                        POS_INPUT_METHOD_HINT_COMPLETION | POS_INPUT_METHOD_HINT_SENSITIVE_DATA,
                        &info);
  g_assert_true (info.sensitive);
  g_assert_false (info.complete);
  g_assert_false (info.glide);

  /* …and keeps the purpose's keys */
  pos_purpose_get_info (POS_INPUT_METHOD_PURPOSE_EMAIL, POS_INPUT_METHOD_HINT_SENSITIVE_DATA, &info);
  g_assert_cmpint (info.keys, ==, POS_PURPOSE_KEYS_EMAIL);
  g_assert_true (info.sensitive);
  g_assert_false (info.glide);
}


/* Render a plan as "sym:width|sym:width" with kept keys by symbol */
static char *
plan_to_string (const char * const *symbols, const PosPurposeSlot *slots, guint n_slots)
{
  GString *str = g_string_new (NULL);

  for (guint i = 0; i < n_slots; i++) {
    const char *symbol = slots[i].keep >= 0 ? symbols[slots[i].keep] : slots[i].symbol;

    g_string_append_printf (str, "%s%s%s:%g", i ? "|" : "",
                            slots[i].keep >= 0 ? "" : "+",
                            symbol ?: "-", slots[i].width);
  }
  return g_string_free (str, FALSE);
}


static char *
plan (PosPurposeKeys keys, const char * const *symbols, const double *widths, guint n)
{
  g_autofree PosPurposeSlot *slots = g_new0 (PosPurposeSlot, n + 3);
  double before = 0.0, after = 0.0;
  guint n_slots;

  n_slots = pos_purpose_plan_row (keys, symbols, widths, n, slots);
  g_assert_cmpuint (n_slots, <=, n + 3);

  /* The row keeps its width */
  for (guint i = 0; i < n; i++)
    before += widths[i];
  for (guint i = 0; i < n_slots; i++)
    after += slots[i].width;
  g_assert_cmpfloat_with_epsilon (before, after, 0.0001);

  return plan_to_string (symbols, slots, n_slots);
}


/* A letter layer's bottom row as the widget builds it: `123` and menu
 * toggles (no symbol), the layout's `,` ` ` `.`, then Enter */
static const char *latin_symbols[] = { NULL, NULL, ",", " ", ".", "KEY_ENTER" };
static const double latin_widths[] = { 1.0, 1.0, 1.0, 4.0, 1.0, 2.0 };

static void
test_plan_text (void)
{
  g_autofree char *str = plan (POS_PURPOSE_KEYS_TEXT, latin_symbols, latin_widths, 6);

  g_assert_cmpstr (str, ==, "-:1|-:1|,:1| :4|.:1|KEY_ENTER:2");
}


static void
test_plan_email (void)
{
  g_autofree char *str = plan (POS_PURPOSE_KEYS_EMAIL, latin_symbols, latin_widths, 6);

  g_assert_cmpstr (str, ==, "-:1|-:1|+@:1| :4|.:1|KEY_ENTER:2");
}


static void
test_plan_url (void)
{
  g_autofree char *str = plan (POS_PURPOSE_KEYS_URL, latin_symbols, latin_widths, 6);

  g_assert_cmpstr (str, ==, "-:1|-:1|+/:1| :2.5|.:1|+.com:1.5|KEY_ENTER:2");
}


static void
test_plan_no_space (void)
{
  const char *symbols[] = { "a", "b", "KEY_ENTER" };
  const double widths[] = { 1.0, 1.0, 2.0 };
  g_autofree char *email = plan (POS_PURPOSE_KEYS_EMAIL, symbols, widths, 3);
  g_autofree char *url = plan (POS_PURPOSE_KEYS_URL, symbols, widths, 3);
  g_autofree char *empty = plan (POS_PURPOSE_KEYS_URL, NULL, NULL, 0);

  g_assert_cmpstr (email, ==, "a:1|b:1|KEY_ENTER:2");
  g_assert_cmpstr (url, ==, "a:1|b:1|KEY_ENTER:2");
  g_assert_cmpstr (empty, ==, "");
}


/* Persian: `،` left of space, a zero-width non-joiner and `.` right */
static void
test_plan_other_script (void)
{
  const char *symbols[] = { NULL, NULL, "،", " ", "‌", ".", "KEY_ENTER" };
  const double widths[] = { 1.0, 1.0, 1.0, 3.0, 1.0, 1.0, 2.0 };
  g_autofree char *email = plan (POS_PURPOSE_KEYS_EMAIL, symbols, widths, 7);
  g_autofree char *url = plan (POS_PURPOSE_KEYS_URL, symbols, widths, 7);

  g_assert_cmpstr (email, ==, "-:1|-:1|+@:1| :3|‌:1|.:1|KEY_ENTER:2");
  /* Space 3 has no room for `.com` (it would go below the minimum of 2) */
  g_assert_cmpstr (url, ==, "-:1|-:1|+/:1| :3|‌:1|.:1|KEY_ENTER:2");
}


/* No `.` in the row: the key right of space becomes one */
static void
test_plan_no_dot (void)
{
  const char *symbols[] = { NULL, ",", " ", ";", "KEY_ENTER" };
  const double widths[] = { 1.0, 1.0, 4.0, 1.0, 2.0 };
  g_autofree char *email = plan (POS_PURPOSE_KEYS_EMAIL, symbols, widths, 5);

  g_assert_cmpstr (email, ==, "-:1|+@:1| :4|+.:1|KEY_ENTER:2");
}


/* Nothing to replace beside space: new keys narrow the space bar */
static void
test_plan_bare_space (void)
{
  const char *symbols[] = { NULL, " ", "KEY_ENTER" };
  const double wide[] = { 1.0, 6.0, 2.0 };
  const double narrow[] = { 1.0, 3.0, 2.0 };
  g_autofree char *email = plan (POS_PURPOSE_KEYS_EMAIL, symbols, wide, 3);
  g_autofree char *url = plan (POS_PURPOSE_KEYS_URL, symbols, wide, 3);
  g_autofree char *url_narrow = plan (POS_PURPOSE_KEYS_URL, symbols, narrow, 3);

  g_assert_cmpstr (email, ==, "-:1|+@:1| :4|+.:1|KEY_ENTER:2");
  g_assert_cmpstr (url, ==, "-:1|+/:1| :2.5|+.:1|+.com:1.5|KEY_ENTER:2");
  /* Space 3: room for `/` only, then it is at the minimum */
  g_assert_cmpstr (url_narrow, ==, "-:1|+/:1| :2|KEY_ENTER:2");
}


/* A row that already has `@` keeps it and its own neighbour */
static void
test_plan_already_there (void)
{
  const char *symbols[] = { NULL, "@", " ", ".", "KEY_ENTER" };
  const double widths[] = { 1.0, 1.0, 4.0, 1.0, 2.0 };
  g_autofree char *email = plan (POS_PURPOSE_KEYS_EMAIL, symbols, widths, 5);

  g_assert_cmpstr (email, ==, "-:1|@:1| :4|.:1|KEY_ENTER:2");
}


/* A `.` left of space is replaced, a `.` then goes right of it */
static void
test_plan_dot_left (void)
{
  const char *symbols[] = { NULL, ".", " ", ",", "KEY_ENTER" };
  const double widths[] = { 1.0, 1.0, 4.0, 1.0, 2.0 };
  g_autofree char *url = plan (POS_PURPOSE_KEYS_URL, symbols, widths, 5);

  g_assert_cmpstr (url, ==, "-:1|+/:1| :2.5|+.:1|+.com:1.5|KEY_ENTER:2");
}


int
main (int argc, char *argv[])
{
  g_test_init (&argc, &argv, NULL);

  g_test_add_func ("/pos/purpose/hint-values", test_hint_values_match_protocol);
  g_test_add_func ("/pos/purpose/purpose-values", test_purpose_values_match_protocol);
  g_test_add_func ("/pos/purpose/info-text", test_info_text);
  g_test_add_func ("/pos/purpose/info-email-url", test_info_email_url);
  g_test_add_func ("/pos/purpose/info-keypad", test_info_keypad);
  g_test_add_func ("/pos/purpose/info-terminal-date", test_info_terminal_date);
  g_test_add_func ("/pos/purpose/sensitive", test_sensitive);
  g_test_add_func ("/pos/purpose/plan-text", test_plan_text);
  g_test_add_func ("/pos/purpose/plan-email", test_plan_email);
  g_test_add_func ("/pos/purpose/plan-url", test_plan_url);
  g_test_add_func ("/pos/purpose/plan-no-space", test_plan_no_space);
  g_test_add_func ("/pos/purpose/plan-other-script", test_plan_other_script);
  g_test_add_func ("/pos/purpose/plan-no-dot", test_plan_no_dot);
  g_test_add_func ("/pos/purpose/plan-bare-space", test_plan_bare_space);
  g_test_add_func ("/pos/purpose/plan-already-there", test_plan_already_there);
  g_test_add_func ("/pos/purpose/plan-dot-left", test_plan_dot_left);

  return g_test_run ();
}
