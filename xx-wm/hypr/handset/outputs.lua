-- SPDX-License-Identifier: MPL-2.0
-- Outputs: every output at its preferred mode, and the per-device scale from
-- the device's phoc.ini (`[output:NAME]` sections with `scale = N`), the same
-- file the phoc and river sessions read. This replaces the river session's
-- wlr-randr calls. Hyprland applies monitor rules on every reload.

local M = {}

function M.scales(text)
    local out = {}
    local name
    for line in (text or ""):gmatch("[^\n]+") do
        local section = line:match("^%s*%[(.-)%]")
        if section then
            name = section:match("^output:(.+)$")
        elseif name then
            local key, value = line:match("^%s*([%w_]+)%s*=%s*([%d.]+)%s*$")
            if key == "scale" and tonumber(value) then
                out[#out + 1] = { output = name, scale = value }
            end
        end
    end
    return out
end

local function read(path)
    local f = io.open(path, "r")
    if not f then
        return nil
    end
    local text = f:read(65536)
    f:close()
    return text
end

hl.monitor({ output = "", mode = "preferred", position = "auto", scale = "auto" })

local ini = os.getenv("XX_WM_PHOC_INI") or "/usr/share/xx-wm/phoc.ini"
for _, rule in ipairs(M.scales(read(ini))) do
    hl.monitor({ output = rule.output, mode = "preferred", position = "auto", scale = rule.scale })
end

return M
