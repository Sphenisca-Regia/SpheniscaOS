-- SPDX-License-Identifier: MPL-2.0
--
-- The desk binds: piercing-dots' keybinds.lua with the phone's changes, as
-- one file that calls nothing in `hl` but hl.bind and hl.gesture (the
-- contract in ../hypr/README.md, "The mode file"). Installed as
-- /usr/share/xx-os/hypr/desk/keybinds.lua and used two ways:
--
--   * keyboard mode (C1): the handset profile feeds this file in
--     (hypr/handset/keyboard.lua), with no argument;
--   * desk mode: init.lua runs it with the argument "desk".
--
-- piercing-dots' file runs against a stand-in `hl` that only records its
-- binds and gestures. The phone's changes then replace the recorded entry
-- for the same keys, and every key is bound once at the end. So no bind is
-- registered twice and nothing has to be unbound, and a piercing-dots file
-- that fails to load binds nothing at all (keyboard mode then falls back to
-- its own minimal set).

local mode = ... == "desk" and "desk" or "keyboard"

local source = debug.getinfo(1, "S").source
local here = source:match("^@(.*)/[^/]*$") or "."
local PIERCING_BINDS = here .. "/piercing-dots/hyprland/keybinds.lua"

-- "CTRL + SHIFT + ALT + Delete" and "CTRL + ALT + SHIFT + Delete" are the
-- same keys: upper-case modifiers in a fixed order, then the key as written.
local function norm(keys)
    local parts = {}
    for p in tostring(keys):gmatch("[^+]+") do
        parts[#parts + 1] = p:match("^%s*(.-)%s*$")
    end
    local key = table.remove(parts)
    for i, m in ipairs(parts) do
        parts[i] = m:upper()
    end
    table.sort(parts)
    parts[#parts + 1] = key or ""
    return table.concat(parts, "+")
end

local binds = {} -- { keys, dispatcher, flags } in order
local index = {} -- norm(keys) -> position in binds
local gestures = {}

local function record(keys, dispatcher, flags)
    local k = norm(keys)
    local entry = { keys, dispatcher, flags }
    if index[k] then
        binds[index[k]] = entry
    else
        binds[#binds + 1] = entry
        index[k] = #binds
    end
end

local function drop(keys)
    local k = norm(keys)
    if index[k] then
        binds[index[k]] = false
        index[k] = nil
    end
end

-- piercing-dots' binds -------------------------------------------------------

-- Only the dispatchers (hl.dsp, and hl.exec_cmd for gesture callbacks, which
-- run later) reach the real `hl`. Any other call is logged and skipped, so
-- the file stays binds-only whatever a later piercing-dots adds.
local recorder = setmetatable({
    bind = record,
    gesture = function(spec)
        gestures[#gestures + 1] = spec
    end,
    dsp = hl.dsp,
    exec_cmd = function(...)
        return hl.exec_cmd(...)
    end,
}, {
    __index = function(_, name)
        return function()
            print("xx-os desk binds: skipped hl." .. tostring(name) .. " in " .. PIERCING_BINDS)
        end
    end,
})
local env = setmetatable({ hl = recorder }, { __index = _G })
local chunk, load_err = loadfile(PIERCING_BINDS, "t", env)
if not chunk then
    error("desk binds: " .. tostring(load_err))
end
chunk()

-- The phone's changes ----------------------------------------------------------

-- Hyprland runs exec commands with /bin/sh -c. first_of builds a command that
-- starts the first candidate present: { probe, command } pairs, where probe
-- is a shell test. If none is present, the shell's notification daemon says
-- which app is missing instead of the key doing nothing.
local function have(cmd)
    return "command -v " .. cmd .. " >/dev/null 2>&1"
end

local function flatpak(id)
    return "flatpak info " .. id .. " >/dev/null 2>&1"
end

local function first_of(what, candidates)
    local parts = {}
    for i, c in ipairs(candidates) do
        local kw = (i == 1) and "if " or "elif "
        parts[#parts + 1] = kw .. c[1] .. "; then exec " .. c[2] .. ";"
    end
    parts[#parts + 1] = "else exec notify-send -a xx-desk '" .. what .. " is not installed'; fi"
    return table.concat(parts, " ")
end

local function run(cmd)
    return hl.dsp.exec_cmd(cmd)
end

-- Browser. Waterfox ships an aarch64 build upstream but not in ALARM;
-- Chromium is in ALARM and is what the package depends on.
record("SUPER + C", run(first_of("A browser", {
    { have("waterfox"), "waterfox" },
    { flatpak("net.waterfox.waterfox"), "flatpak run net.waterfox.waterfox" },
    { have("chromium"), "chromium" },
    { have("firefox"), "firefox" },
})))

-- Discord has no arm64 Linux client (upstream or Flathub): the web app.
record("SUPER + D", run(first_of("Discord", {
    { have("discord"), "discord" },
    { have("chromium"), "chromium --app=https://discord.com/app" },
    { have("firefox"), "firefox --new-window https://discord.com/app" },
})))

-- VS Code ships arm64 upstream but not in ALARM; Neovim is the owner's
-- other editor (Super+V).
record("SUPER + ALT + V", run(first_of("VS Code", {
    { have("code"), "code" },
    { flatpak("com.visualstudio.code"), "flatpak run com.visualstudio.code" },
    { have("nvim"), "kitty nvim" },
})))

-- Obsidian ships an arm64 AppImage upstream, not in ALARM.
record("SUPER + B", run(first_of("Obsidian", {
    { have("obsidian"), "obsidian" },
    { flatpak("md.obsidian.Obsidian"), "flatpak run md.obsidian.Obsidian" },
})))

-- opencode desktop ships arm64 upstream, not in ALARM; the opencode CLI is
-- in ALARM.
record("SUPER + SHIFT + V", run(first_of("opencode", {
    { have("opencode-desktop"), "opencode-desktop" },
    { have("opencode"), "kitty opencode" },
})))

-- Mission Center is in ALARM, so no flatpak needed; htop if it is missing.
record("CTRL + ALT + Delete", run(first_of("Mission Center", {
    { have("missioncenter"), "missioncenter" },
    { flatpak("io.missioncenter.MissionCenter"), "flatpak run io.missioncenter.MissionCenter" },
    { have("htop"), "kitty htop" },
})))

-- Power and lock go through logind, the way the XX-WM power menu does:
-- no sudo, no hyprlock (C2: the XX-WM lock shows on a logind lock request).
local LOGIN1 = "busctl call org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager"
record("CTRL + ALT + SHIFT + K", run(LOGIN1 .. " PowerOff b false"))
record("CTRL + SHIFT + ALT + Delete", run(LOGIN1 .. " PowerOff b false"))
record("SUPER + SHIFT + grave", run("sleep 0.1 && " .. LOGIN1 .. " Suspend b false"), { locked = true })
record("SUPER + grave", run("loginctl lock-session"))

-- piercing-dots' touch keys (bbe62c7) drive its touch-gestures.sh, which the
-- desk does not start (it comes from execs.lua): the shell owns the phone's
-- touch gestures (lisgd) and on-screen keyboard. Rotation lock would only
-- flip a flag that touch-gestures.sh's auto-rotate reads, and that never
-- runs here; the keyboard key would bring up wvkbd as a second keyboard
-- beside the shell's. Both stay unbound in both modes.
drop("XF86RotationLockToggle")
drop("XF86ScreenSaver")

if mode == "desk" then
    -- The top bar is the xx-desk-waybar user unit, not a setsid'd waybar.
    record("SUPER + R", run(
        "if systemctl --user -q is-active xx-desk-waybar.service; "
            .. "then exec systemctl --user stop xx-desk-waybar.service; "
            .. "else exec systemctl --user start xx-desk-waybar.service; fi"
    ))
else
    -- Keyboard mode keeps the handset's own bar; there is no desk bar to toggle.
    drop("SUPER + R")
end

-- Bind -------------------------------------------------------------------------

for _, b in ipairs(binds) do
    if b then
        if b[3] ~= nil then
            hl.bind(b[1], b[2], b[3])
        else
            hl.bind(b[1], b[2])
        end
    end
end

for _, g in ipairs(gestures) do
    -- The handset profile already swipes workspaces with three fingers
    -- (hypr/handset/input.lua); keyboard mode does not register it twice.
    local dup = mode == "keyboard" and g.fingers == 3 and g.direction == "horizontal"
    if not dup then
        hl.gesture(g)
    end
end
