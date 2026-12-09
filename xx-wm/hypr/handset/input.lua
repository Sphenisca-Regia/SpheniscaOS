-- SPDX-License-Identifier: MPL-2.0
-- Handset input. The hardware keymap follows the shell's `keyboard_layout`
-- setting, which the session script exports as XKB_DEFAULT_LAYOUT /
-- XKB_DEFAULT_VARIANT (Hyprland takes its keymap from input:kb_layout, not
-- from those variables).
--
-- Touch gestures stay with the shell (its bottom-edge gesture surface and
-- the app switcher). Hyprland 0.57's own touchscreen gesture is only an
-- edge workspace swipe (gestures:workspace_swipe_touch), off here; hl.gesture
-- is for touchpads (src/managers/input/InputManager.cpp), so the
-- three-finger workspace swipe below serves a keyboard folio's touchpad.

hl.config({
    input = {
        kb_layout = os.getenv("XKB_DEFAULT_LAYOUT") or "us",
        kb_variant = os.getenv("XKB_DEFAULT_VARIANT") or "",
        follow_mouse = 1,
        touchpad = { natural_scroll = true },
    },
    gestures = {
        workspace_swipe_touch = false,
    },
})

hl.gesture({ fingers = 3, direction = "horizontal", action = "workspace" })
