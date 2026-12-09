-- SPDX-License-Identifier: MPL-2.0
-- Handset look: no gaps, borders, rounding, blur or shadow (one app fills the
-- work area; the GPU is llvmpipe until Panthor works, M6), a black
-- background, and workspace switches that fade (every app has a workspace
-- of its own, so switching apps is a workspace switch).

hl.config({
    general = {
        gaps_in = 0,
        gaps_out = 0,
        border_size = 0,
    },
    decoration = {
        rounding = 0,
        blur = { enabled = false },
        shadow = { enabled = false },
    },
    misc = {
        disable_hyprland_logo = true,
        disable_splash_rendering = true,
        force_default_wallpaper = 0,
        background_color = "rgba(000000ff)",
        -- The shell owns screen power (pocket check, proximity, call
        -- screen); a key or a touch must not wake the panel behind its back.
        key_press_enables_dpms = false,
        mouse_move_enables_dpms = false,
        -- Launching an app the shell already has open asks for focus
        -- (xdg-activation); bring it forward.
        focus_on_activate = true,
        -- If the shell (the lock client) dies while locked, Hyprland keeps
        -- the session locked and shows its fallback screen; the restarted
        -- shell must be allowed to take the lock over again
        -- (src/managers/SessionLockManager.cpp, onNewSessionLock).
        allow_session_lock_restore = true,
    },
    ecosystem = {
        no_update_news = true,
        no_donation_nag = true,
    },
    animations = { enabled = true },
})

hl.curve("xxFade", { type = "bezier", points = { { 0.2, 0 }, { 0, 1 } } })
hl.animation({ leaf = "workspaces", enabled = true, speed = 2, bezier = "xxFade", style = "fade" })
hl.animation({ leaf = "windows", enabled = true, speed = 2, bezier = "xxFade", style = "popin 90%" })
-- The shell animates its own surfaces (bar, shade, keyboard).
hl.animation({ leaf = "layers", enabled = false })
