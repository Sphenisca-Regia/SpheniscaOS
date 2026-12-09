-- SPDX-License-Identifier: MPL-2.0
-- The mode xx-dock publishes in $XDG_RUNTIME_DIR/xx-dock/mode: one word,
-- `handset`, `keyboard` or `desk`, optionally followed by a newline. A JSON
-- object with a string `mode` field is read too. Anything else, or no file,
-- counts as handset. xx-hypr-ipc reads the same file the same way.

local M = {}

local KNOWN = { handset = true, keyboard = true, desk = true }

function M.parse(text)
    if type(text) ~= "string" then
        return "handset"
    end
    local word = text:match("^%s*(%a+)%s*$")
    if not word then
        word = text:match('"mode"%s*:%s*"(%a+)"')
    end
    if word and KNOWN[word] then
        return word
    end
    return "handset"
end

function M.path()
    local runtime = os.getenv("XDG_RUNTIME_DIR")
    if not runtime or runtime == "" then
        return nil
    end
    return runtime .. "/xx-dock/mode"
end

function M.read()
    local path = M.path()
    if not path then
        return "handset"
    end
    local f = io.open(path, "r")
    if not f then
        return "handset"
    end
    local text = f:read(4096)
    f:close()
    return M.parse(text)
end

return M
