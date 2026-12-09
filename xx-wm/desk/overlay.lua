-- SPDX-License-Identifier: MPL-2.0
--
-- Phone overlay for the piercing-dots desk profile, loaded by init.lua after
-- the piercing-dots files. Only what has to differ on the phone lives here:
-- the machine lines (LG monitors, DSI-1, goodix, workspace pins, workstation
-- apps) never load on SpheniscaOS, because piercing-dots' host profile keeps
-- them to the workstations (C5).

local DESK = "/usr/share/xx-os/hypr/desk"
local DEVICE_FILE = "/usr/share/xx-os/hypr/device.lua"

-- Monitors ---------------------------------------------------------------

-- Any monitor without its own rule: its preferred mode, placed and scaled
-- automatically. An empty output name is Hyprland's fallback rule.
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = "auto" })

-- The phone's own panel and input devices come from the device package,
-- which installs DEVICE_FILE returning
--   { panel = <hl.monitor table>, devices = { <hl.device table>, ... } }
-- Both keys are optional. A missing file is normal (no device package yet).
-- A broken one must not cost the rest of the overlay, so its error is
-- raised only at the end, where Hyprland lists it among the config errors.
local device_error = nil

local function apply_device(dev)
    if type(dev) ~= "table" then
        return "device.lua must return a table"
    end
    if dev.panel ~= nil then
        if type(dev.panel) ~= "table" or type(dev.panel.output) ~= "string" then
            return "device.lua: panel must be a table with an output name"
        end
        hl.monitor(dev.panel)
    end
    if dev.devices ~= nil then
        if type(dev.devices) ~= "table" then
            return "device.lua: devices must be a list of tables"
        end
        for i, d in ipairs(dev.devices) do
            if type(d) ~= "table" or type(d.name) ~= "string" then
                return "device.lua: devices[" .. i .. "] needs a name"
            end
            hl.device(d)
        end
    end
    return nil
end

local probe = io.open(DEVICE_FILE, "r")
if probe ~= nil then
    probe:close()
    local ok, result = pcall(dofile, DEVICE_FILE)
    if ok then
        device_error = apply_device(result)
    else
        device_error = "device.lua: " .. tostring(result)
    end
end

-- Rendering --------------------------------------------------------------

-- Software rendering (llvmpipe) cannot afford piercing-dots' 3-pass xray
-- blur or translucent inactive windows. Back on with Panthor (M6, M-C5).
hl.config({
    decoration = {
        inactive_opacity = 1.0,
        blur = { enabled = false },
    },
})

-- Lock ---------------------------------------------------------------------

-- If the shell dies while the session is locked, Hyprland keeps the session
-- locked. The restarted shell must be allowed to take the lock over, in this
-- profile as in the handset one: a reload re-reads the option from whichever
-- profile is active (Hyprland 0.57.2, SessionLockManager.cpp onNewSessionLock).
-- piercing-dots sets it too; the phone does not depend on that.
hl.config({ misc = { allow_session_lock_restore = true } })

-- Binds ------------------------------------------------------------------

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

local function rebind(keys, dispatcher, flags)
    hl.unbind(keys)
    if flags ~= nil then
        hl.bind(keys, dispatcher, flags)
    else
        hl.bind(keys, dispatcher)
    end
end

local function run(cmd)
    return hl.dsp.exec_cmd(cmd)
end

-- Browser. Waterfox ships an aarch64 build upstream but not in ALARM;
-- Chromium is in ALARM and is what the package depends on.
rebind("SUPER + C", run(first_of("A browser", {
    { have("waterfox"), "waterfox" },
    { flatpak("net.waterfox.waterfox"), "flatpak run net.waterfox.waterfox" },
    { have("chromium"), "chromium" },
    { have("firefox"), "firefox" },
})))

-- Discord has no arm64 Linux client (upstream or Flathub): the web app.
rebind("SUPER + D", run(first_of("Discord", {
    { have("discord"), "discord" },
    { have("chromium"), "chromium --app=https://discord.com/app" },
    { have("firefox"), "firefox --new-window https://discord.com/app" },
})))

-- VS Code ships arm64 upstream but not in ALARM; Neovim is the owner's
-- other editor (Super+V).
rebind("SUPER + ALT + V", run(first_of("VS Code", {
    { have("code"), "code" },
    { flatpak("com.visualstudio.code"), "flatpak run com.visualstudio.code" },
    { have("nvim"), "kitty nvim" },
})))

-- Obsidian ships an arm64 AppImage upstream, not in ALARM.
rebind("SUPER + B", run(first_of("Obsidian", {
    { have("obsidian"), "obsidian" },
    { flatpak("md.obsidian.Obsidian"), "flatpak run md.obsidian.Obsidian" },
})))

-- opencode desktop ships arm64 upstream, not in ALARM; the opencode CLI is
-- in ALARM.
rebind("SUPER + SHIFT + V", run(first_of("opencode", {
    { have("opencode-desktop"), "opencode-desktop" },
    { have("opencode"), "kitty opencode" },
})))

-- Mission Center is in ALARM, so no flatpak needed; htop if it is missing.
rebind("CTRL + ALT + Delete", run(first_of("Mission Center", {
    { have("missioncenter"), "missioncenter" },
    { flatpak("io.missioncenter.MissionCenter"), "flatpak run io.missioncenter.MissionCenter" },
    { have("htop"), "kitty htop" },
})))

-- Power and lock go through logind, the way the XX-WM power menu does:
-- no sudo, no hyprlock (C2: the XX-WM lock shows on a logind lock request).
local LOGIN1 = "busctl call org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager"
rebind("CTRL + ALT + SHIFT + K", run(LOGIN1 .. " PowerOff b false"))
rebind("CTRL + SHIFT + ALT + Delete", run(LOGIN1 .. " PowerOff b false"))
rebind("SUPER + SHIFT + grave", run("sleep 0.1 && " .. LOGIN1 .. " Suspend b false"), { locked = true })
rebind("SUPER + grave", run("loginctl lock-session"))

-- The top bar is the xx-desk-waybar user unit, not a setsid'd waybar.
rebind("SUPER + R", run(
    "if systemctl --user -q is-active xx-desk-waybar.service; "
        .. "then exec systemctl --user stop xx-desk-waybar.service; "
        .. "else exec systemctl --user start xx-desk-waybar.service; fi"
))

if device_error ~= nil then
    error(device_error)
end
