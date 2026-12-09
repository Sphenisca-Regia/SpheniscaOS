-- SPDX-License-Identifier: MPL-2.0
-- A stand-in for Hyprland's `hl` table: every call is printed as one line,
-- `CALL <dotted name> <args>`, with tables serialised with sorted keys; a
-- call returns `{ name = <dotted name>, arg = <first argument> }`.
-- Run as `lua hypr_stub.lua <entry file>`; it never talks to a compositor.

local out = print

local function ser(v, depth)
    depth = depth or 0
    local t = type(v)
    if t == "table" then
        if depth > 4 then
            return "{...}"
        end
        local keys = {}
        for k in pairs(v) do
            keys[#keys + 1] = k
        end
        table.sort(keys, function(a, b)
            return tostring(a) < tostring(b)
        end)
        local parts = {}
        for _, k in ipairs(keys) do
            parts[#parts + 1] = tostring(k) .. "=" .. ser(v[k], depth + 1)
        end
        return "{" .. table.concat(parts, ",") .. "}"
    elseif t == "string" then
        return string.format("%q", v)
    elseif t == "function" then
        return "fn"
    end
    return tostring(v)
end

local function recorder(name)
    return setmetatable({}, {
        __index = function(self, key)
            local child = recorder(name == "" and key or (name .. "." .. key))
            rawset(self, key, child)
            return child
        end,
        __call = function(_, ...)
            local args = table.pack(...)
            local parts = {}
            for i = 1, args.n do
                parts[#parts + 1] = ser(args[i])
            end
            out("CALL " .. name .. " " .. table.concat(parts, " "))
            if name == "on" and os.getenv("XX_STUB_FIRE_START") and args[1] == "hyprland.start" then
                args[2]()
            end
            -- The result names the call and carries its first argument, so
            -- a bind's line shows what it runs.
            return { name = name, arg = args[1] }
        end,
    })
end

hl = recorder("")

print = function(...)
    local parts = {}
    for i = 1, select("#", ...) do
        parts[#parts + 1] = tostring((select(i, ...)))
    end
    out("LOG " .. table.concat(parts, " "))
end

dofile(arg[1])
