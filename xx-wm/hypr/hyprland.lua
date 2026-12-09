-- SPDX-License-Identifier: MPL-2.0
-- XX-WM entry file for Hyprland (Lua config, written against Hyprland 0.57.2;
-- needs 0.56 or later). Installed as /usr/share/xx-os/hypr/hyprland.lua; the
-- session starts Hyprland with `--config` pointing here, so the user's own
-- ~/.config/hypr/hyprland.lua is not read.
--
-- It loads one profile: `xx/active`, a link in the user's config
-- ($XDG_CONFIG_HOME/hypr/xx/active) that xx-dock points at
-- /usr/share/xx-os/hypr/handset or /usr/share/xx-os/hypr/desk before it runs
-- `hyprctl reload`. Hyprland 0.57 builds a fresh Lua state on every reload
-- (src/config/lua/ConfigManager.cpp, reinitLuaState), so a switched link
-- takes effect on the next reload. With no link, or a broken one, the
-- handset profile loads: the phone screen stays usable whatever xx-dock does.
--
-- Profiles load their own files as `<profile>.<file>` (`handset.rules`),
-- found under the profile root below, never through the link.

local root = os.getenv("XX_OS_HYPR_DIR") or "/usr/share/xx-os/hypr"

local config_home = os.getenv("XDG_CONFIG_HOME")
if not config_home or config_home == "" then
    config_home = (os.getenv("HOME") or "") .. "/.config"
end

package.path = table.concat({
    config_home .. "/hypr/?/init.lua",
    root .. "/?.lua",
    root .. "/?/init.lua",
    package.path,
}, ";")

-- Session-wide, whatever the profile: the XX-WM shell (bar, home screen,
-- lock, notifications) lives for the whole session in both modes (design
-- 4.2, C2/C3). `hyprland.start` fires once, on the first frame, never on a
-- reload (src/render/Renderer.cpp).
hl.on("hyprland.start", function()
    local libexec = os.getenv("XX_WM_LIBEXEC") or "/usr/libexec"
    hl.exec_cmd(libexec .. "/xx-wm-hyprland-init")
end)

local ok, err = pcall(require, "xx/active")
if not ok then
    local first = tostring(err):match("^[^\n]*")
    print("xx-os: no usable xx/active profile (" .. first .. "); loading the handset profile")
    require("handset")
end
