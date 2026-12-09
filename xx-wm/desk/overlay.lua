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

-- The phone's bind changes (app fallbacks, power and lock through logind,
-- the bar unit) live in keybinds.lua, which init.lua runs in place of
-- piercing-dots' keybinds.lua; keyboard mode uses the same file.

if device_error ~= nil then
    error(device_error)
end
