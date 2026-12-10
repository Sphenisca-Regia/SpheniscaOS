-- SPDX-License-Identifier: MPL-2.0
--
-- Desk profile entry: the owner's piercing-dots desktop, then the phone overlay.
--
-- Installed as /usr/share/xx-os/hypr/desk/init.lua. The Hyprland entry file
-- does require("xx/active"), and xx-dock points the xx/active link in the
-- user's Hyprland config at /usr/share/xx-os/hypr/desk/ when docked, so this
-- file loads as xx/active/init.lua. See README.md for the contract.

-- Our own directory, as Lua found us (through the link, which is fine).
local source = debug.getinfo(1, "S").source
local here = source:match("^@(.*)/[^/]*$") or "."

-- The packaged piercing-dots tree comes first on the search path, so a
-- ~/.config/hypr/hyprland/ left over from a workstation install is never
-- picked up in its place. Restored at the end.
local saved_path = package.path
package.path = here .. "/piercing-dots/?.lua;" .. here .. "/piercing-dots/?/init.lua;" .. saved_path

-- The phone loads no machine parts from piercing-dots (no LG monitors, no
-- DSI-1 rotation, no workstation apps), whatever /etc/os-release says.
require("hyprland/host").use("sphenisca")

-- piercing-dots' hyprland.lua, minus execs: its hyprland.start handler only
-- runs when the compositor starts, never on the reload that docks, and the
-- session-wide services it starts belong to the session, not to a profile.
-- Also minus the optional ~/.config/hypr/local.lua it loads last: per-machine
-- lines for the phone live in overlay.lua and its device file.
require("hyprland/env")
require("hyprland/general")
-- piercing-dots' keybinds.lua with the phone's changes, each key bound once.
-- The same file serves keyboard mode (hypr/handset/keyboard.lua).
assert(loadfile(here .. "/keybinds.lua"))("desk")
require("hyprland/rules")
require("hyprland/hypr-dynamic-cursor")

package.path = saved_path

-- What has to differ on the phone.
dofile(here .. "/overlay.lua")
