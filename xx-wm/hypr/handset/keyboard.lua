-- SPDX-License-Identifier: MPL-2.0
-- Keyboard mode (C1, accepted 2026-12-09): the handset layout plus the
-- piercing-dots binds, loaded when xx-dock reports `keyboard`.
--
-- The binds come from the desk profile: a Lua file that only calls hl.bind
-- (and hl.gesture), as piercing-dots' keybinds.lua does. Its path is the one
-- line below; the desk lane's xx-wm/desk/README.md is the contract for it.
-- If the file is missing or fails, a minimal set of handset binds loads
-- instead, so a connected keyboard always does something.

local M = {}

M.DESK_BINDS = (os.getenv("XX_OS_HYPR_DIR") or "/usr/share/xx-os/hypr") .. "/desk/keybinds.lua"

local function fallback()
    local mod = "SUPER"
    hl.bind(mod .. " + Q", hl.dsp.window.close())
    hl.bind(mod .. " + SHIFT + F", hl.dsp.window.fullscreen({ action = "toggle" }))
    for i = 1, 10 do
        local key = tostring(i % 10)
        hl.bind(mod .. " + " .. key, hl.dsp.focus({ workspace = i }))
        hl.bind(mod .. " + SHIFT + " .. key, hl.dsp.window.move({ workspace = i, follow = false }))
    end
end

-- Feed one binds file into this config. Returns true when it ran.
function M.feed(path)
    local chunk, err = loadfile(path)
    if not chunk then
        print("xx-os keyboard mode: " .. tostring(err))
        return false
    end
    local ok, run_err = pcall(chunk)
    if not ok then
        print("xx-os keyboard mode: " .. path .. ": " .. tostring(run_err))
        return false
    end
    return true
end

function M.load(path)
    if not M.feed(path or M.DESK_BINDS) then
        fallback()
    end
end

return M
