-- SPDX-License-Identifier: MPL-2.0
-- Handset window and layer rules (design 4.4).
--
-- Every app opens on a workspace of its own and is maximised. Maximised is a
-- Hyprland fullscreen state sized to the monitor's work area, i.e. the screen
-- minus the exclusive zones of layer surfaces: the shell's status bar and
-- xx-keyboard (src/managers/fullscreen/handler/FullscreenHandler.cpp). Only
-- one window per workspace can hold that state, hence one app per
-- workspace; activating an app from the shell's switcher focuses it, which
-- switches to its workspace (the fade in look.lua).
--
-- Static rule effects apply in order, a later rule overriding an earlier one
-- (src/desktop/rule/windowRule/WindowRuleApplicator.cpp); match values are
-- full regex matches (RE2), `negative:` inverts one.

local PIP_TITLE = "(?i)^picture.in.picture$"

hl.window_rule({
    name = "xx-handset-app",
    match = { modal = false, title = "negative:" .. PIP_TITLE },
    workspace = "empty",
    maximize = true,
})

-- Dialogs: modal toplevels float, centred, on their parent's workspace.
hl.window_rule({
    name = "xx-handset-dialog",
    match = { modal = true },
    float = true,
    center = true,
    maximize = false,
})

-- Picture-in-picture: floating, pinned over every workspace, bottom right
-- above where the keyboard sits, 16:9 at half the screen width.
hl.window_rule({
    name = "xx-handset-pip",
    match = { title = PIP_TITLE },
    float = true,
    pin = true,
    maximize = false,
    size = "monitor_w*0.5 monitor_w*0.28125",
    move = "monitor_w*0.48 monitor_h*0.55",
    keep_aspect_ratio = true,
})

-- The shell's layer surfaces draw and animate themselves; Hyprland only has
-- to respect their exclusive zones, which it does for maximised windows.
hl.layer_rule({
    name = "xx-handset-shell-layers",
    match = { namespace = "^(xx-wm-.*|osk)$" },
    no_anim = true,
})
