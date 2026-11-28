-- Dev-only live reload for the city resources. Never ship this to a public server.
--
-- 1. Watches reload_stamp.json in this resource's folder. fxserver_setup.py rewrites it after a
--    deploy, listing the resources whose files changed; they restart within about a second while
--    the server and the game stay up.
-- 2. Adds a `cityreload` command for the F8 console or the server console. With no arguments it
--    refreshes and restarts every city_* resource; with names it restarts only those, e.g.
--    `cityreload city_map_nyc_midtown_3x3`.
--
-- Needs in server.cfg (fxserver_setup.py writes both):
--   add_ace resource.city_devreload command allow
--   set city_devreload_enabled 1

local SELF = GetCurrentResourceName()
local STAMP_FILE = 'reload_stamp.json'
local BLANK_WORLD = 'city_blank_world'

local function enabled()
    return GetConvarInt('city_devreload_enabled', 0) == 1
end

local function cityResources()
    local names = {}
    for i = 0, GetNumResources() - 1 do
        local name = GetResourceByFindIndex(i)
        if name and name ~= SELF and name:sub(1, 5) == 'city_' then
            names[#names + 1] = name
        end
    end
    table.sort(names, function(a, b)
        -- The blank world goes first so the city's own files register after it.
        if a == BLANK_WORLD then return b ~= BLANK_WORLD end
        if b == BLANK_WORLD then return false end
        return a < b
    end)
    return names
end

local function reload(names, why)
    ExecuteCommand('refresh')
    if not names or #names == 0 then
        names = cityResources()
    end
    local done = {}
    for _, name in ipairs(names) do
        if name ~= SELF then
            local state = GetResourceState(name)
            if state == 'started' or state == 'starting' then
                ExecuteCommand('restart ' .. name)
            else
                ExecuteCommand('ensure ' .. name)
            end
            done[#done + 1] = name
        end
    end
    print(('[city_devreload] %s: reloaded %s'):format(why, table.concat(done, ', ')))
end

local lastStamp = LoadResourceFile(SELF, STAMP_FILE)

CreateThread(function()
    while true do
        Wait(1000)
        if enabled() then
            local raw = LoadResourceFile(SELF, STAMP_FILE)
            if raw and raw ~= lastStamp then
                lastStamp = raw
                local ok, data = pcall(json.decode, raw)
                local names = (ok and type(data) == 'table' and type(data.resources) == 'table') and data.resources or nil
                reload(names, 'deploy')
            end
        end
    end
end)

RegisterCommand('cityreload', function(source, args)
    if not enabled() then
        print('[city_devreload] disabled: add "set city_devreload_enabled 1" to server.cfg')
        return
    end
    reload(#args > 0 and args or nil, source == 0 and 'console' or ('player ' .. tostring(source)))
end, false)

print(('[city_devreload] ready (%s)'):format(enabled() and 'enabled' or 'disabled'))
