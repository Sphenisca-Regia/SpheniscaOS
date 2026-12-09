-- SPDX-License-Identifier: MPL-2.0
-- Handset profile (design 4.2 and 4.4): the XX-WM shell on the phone screen,
-- one app at a time between the status bar and the keyboard. Installed to
-- /usr/share/xx-os/hypr/handset/ and loaded through the `xx/active` link (see
-- ../hyprland.lua). Hyprland 0.57.2 Lua API; checked against its source.
--
-- Keyboard mode (C1) is this profile plus `handset.keyboard`: xx-dock writes
-- `keyboard` to $XDG_RUNTIME_DIR/xx-dock/mode, leaves the link on handset and
-- reloads.

require("handset.look")
require("handset.outputs")
require("handset.rules")
require("handset.input")

local mode = require("handset.mode")
if mode.read() == "keyboard" then
    require("handset.keyboard").load()
end
