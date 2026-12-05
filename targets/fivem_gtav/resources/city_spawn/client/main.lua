local spawnPresets = {}
local spawnedOnce = false
local spawnFinished = false  -- set once spawnAt has placed the player (the fall catch waits for it)
local noclip = false
local noclipSpeed = 1.0
local qaCam = nil

for key, value in pairs(Config.CustomTextEntries or {}) do AddTextEntry(key, value) end

CreateThread(function()
    local raw = LoadResourceFile(GetCurrentResourceName(), 'data/spawns.json')
    if raw then spawnPresets = json.decode(raw) or {} end
end)

local function loadModel(modelName)
    local hash = type(modelName) == 'number' and modelName or GetHashKey(modelName)
    if not IsModelInCdimage(hash) or not IsModelValid(hash) then return nil end
    RequestModel(hash)
    local deadline = GetGameTimer() + 10000
    while not HasModelLoaded(hash) and GetGameTimer() < deadline do Wait(0) end
    if not HasModelLoaded(hash) then return nil end
    return hash
end

-- probeZ: where to search down for the ground from. Presets search from 120 m above (open city);
-- `tp x y z` with an explicit height searches from just above it, so it lands on that floor
-- (e.g. inside an interior) instead of on the roof above it.
function spawnAt(x, y, z, heading, label, probeZ)
    ShutdownLoadingScreen()
    ShutdownLoadingScreenNui()
    if IsPlayerSwitchInProgress() then StopPlayerSwitch() end

    local model = loadModel(Config.Model)
    if model then
        SetPlayerModel(PlayerId(), model)
        SetModelAsNoLongerNeeded(model)
    end

    NetworkResurrectLocalPlayer(x + 0.0, y + 0.0, z + 0.0, (heading or 0.0) + 0.0, true, true, false)
    local ped = PlayerPedId()
    ClearPedTasksImmediately(ped)
    RemoveAllPedWeapons(ped, true)
    ClearPlayerWantedLevel(PlayerId())
    SetEntityInvincible(ped, true)
    SetEntityVisible(ped, true, false)
    SetPlayerControl(PlayerId(), true, 0)
    if qaCam then
        DestroyCam(qaCam, false)
        qaCam = nil
    end
    RenderScriptCams(false, false, 0, true, true)
    DestroyAllCams(true)
    ClearFocus()

    RequestCollisionAtCoord(x, y, z)
    FreezeEntityPosition(ped, true)
    SetEntityCoordsNoOffset(ped, x, y, z, false, false, false)
    SetEntityHeading(ped, heading or 0.0)

    -- Wait for the ground's collision and keep probing until it answers: the terrain-following
    -- collision files are bigger and on a cold start took longer than the old 4 s wait (the player was
    -- then dropped from the preset height).
    local deadline = GetGameTimer() + 12000
    local found, groundZ = false, 0.0
    while GetGameTimer() < deadline do
        RequestCollisionAtCoord(x, y, z)
        if HasCollisionLoadedAroundEntity(ped) then
            found, groundZ = GetGroundZFor_3dCoord(x + 0.0, y + 0.0, (probeZ or (z + 120.0)) + 0.0, false)
            if found then break end
        end
        Wait(100)
    end
    local finalZ = found and (groundZ + 1.0) or z
    SetEntityCoordsNoOffset(ped, x, y, finalZ, false, false, false)
    FreezeEntityPosition(ped, noclip)
    SetEntityCollision(ped, not noclip, not noclip)
    SetGameplayCamRelativeHeading(0.0)
    SetGameplayCamRelativePitch(-5.0, 1.0)
    if IsScreenFadedOut() or IsScreenFadingOut() then
        DoScreenFadeIn(250)
    end
    spawnFinished = true
    print(('[city_spawn] Spawned at %s (x=%.1f, y=%.1f, z=%.1f)'):format(label or 'coords', x, y, finalZ))
    return true
end

local function initialSpawn()
    if spawnedOnce or not NetworkIsSessionStarted() then return end
    spawnedOnce = true
    local s = Config.DefaultSpawn
    spawnAt(s.x, s.y, s.z, s.heading, s.label or 'default')
end

AddEventHandler('playerSpawned', initialSpawn)
AddEventHandler('onClientResourceStart', function(resource)
    if resource ~= GetCurrentResourceName() then return end
    CreateThread(function()
        while not NetworkIsSessionStarted() do Wait(100) end
        Wait(250)
        initialSpawn()
    end)
end)

CreateThread(function()
    while not NetworkIsSessionStarted() do Wait(100) end
    Wait(500)
    initialSpawn()
end)

-- Fall-through safety catch: if a player (or their vehicle) ever ends up under the city's ground,
-- put them back on top. "Under the map" means: no ground below their feet but ground above them.
-- Walking under an elevated highway still has the street below, and flying is skipped. In water
-- (the sea plane is everywhere, also under the city) the ground must also be above them 30 m away on
-- all four sides: bridge and expressway decks are narrower than that, so swimming under one is fine.
local function groundAbove(x, y, z)
    local found, gz = GetGroundZFor_3dCoord(x, y, z + 400.0, false)
    return found and gz > z + 2.0, gz
end

if Config.EnableFallCatch ~= false then
    CreateThread(function()
        while true do
            Wait(500)
            local ped = PlayerPedId()
            -- Only once a spawn has finished: while loading (and while the first spawn loads the player
            -- model) the game parks the player at the world origin.
            if spawnFinished and not noclip and not qaCam and not IsEntityDead(ped) and not IsPedInFlyingVehicle(ped) then
                local p = GetEntityCoords(ped)
                local below = GetGroundZFor_3dCoord(p.x, p.y, p.z + 3.0, false)
                local above, groundZ = false, 0.0
                if not below then
                    above, groundZ = groundAbove(p.x, p.y, p.z)
                    if above and IsEntityInWater(ped) then
                        for _, d in ipairs({ { 30.0, 0.0 }, { -30.0, 0.0 }, { 0.0, 30.0 }, { 0.0, -30.0 } }) do
                            if not groundAbove(p.x + d[1], p.y + d[2], p.z) then
                                above = false
                                break
                            end
                        end
                    end
                end
                if above then
                    local veh = GetVehiclePedIsIn(ped, false)
                    local target = (veh ~= 0) and veh or ped
                    SetEntityCoordsNoOffset(target, p.x, p.y, groundZ + 1.5, false, false, false)
                    SetEntityVelocity(target, 0.0, 0.0, 0.0)
                    print(('[city_spawn] fall catch: moved from z=%.1f back onto the ground at z=%.1f (x=%.1f, y=%.1f)'):format(
                        p.z, groundZ, p.x, p.y))
                end
            end
        end
    end)
end

RegisterCommand('spawns', function()
    local ids = {}; for _, s in ipairs(spawnPresets) do ids[#ids + 1] = s.id end
    local msg = table.concat(ids, ', ')
    print('[city_spawn] Presets: ' .. msg)
    TriggerEvent('chat:addMessage', { args = { 'Spawns', msg } })
end, false)

RegisterCommand('coords', function()
    local p = GetEntityCoords(PlayerPedId()); local h = GetEntityHeading(PlayerPedId())
    local line = ('x=%.2f, y=%.2f, z=%.2f, heading=%.2f'):format(p.x,p.y,p.z,h)
    print('[city_spawn] ' .. line); TriggerEvent('chat:addMessage', { args = { 'Coordinates', line } })
end, false)

if Config.EnableTpCommand then
    RegisterCommand('tp', function(_, args)
        if #args == 1 then
            for _, s in ipairs(spawnPresets) do
                if s.id == args[1] then
                    spawnAt(s.x, s.y, s.z, s.heading, s.id)
                    return
                end
            end
            print('[city_spawn] Unknown preset id: ' .. tostring(args[1]) .. ' (try: tp midtown, tp dumbo)')
            TriggerEvent('chat:addMessage', { args = { 'Teleport', 'Unknown preset id.' } }); return
        end
        if #args >= 2 then
            local x,y,z=tonumber(args[1]),tonumber(args[2]),tonumber(args[3])
            if x and y then
                local p = GetEntityCoords(PlayerPedId())
                spawnAt(x, y, z or p.z, GetEntityHeading(PlayerPedId()), 'custom', z and (z + 2.0) or nil)
                return
            end
        end
        print('[city_spawn] Usage: tp <id> or tp <x> <y> [z]')
        TriggerEvent('chat:addMessage', { args = { 'Teleport', 'Usage: /tp <id> or /tp <x> <y> [z]' } })
    end, false)

    -- QA check that game content still loads (for example DLC vehicles after the level file swap).
    -- qamodel <name> [<name> ...]
    RegisterCommand('qamodel', function(_, args)
        for _, name in ipairs(args) do
            local hash = GetHashKey(name)
            print(('[city_spawn] qamodel %s: in game files=%s, valid=%s, vehicle=%s'):format(
                name, tostring(IsModelInCdimage(hash)), tostring(IsModelValid(hash)), tostring(IsModelAVehicle(hash))))
        end
    end, false)

    -- QA time of day, for checking night lighting: qatime <hour> [minute]   (qatime off = server clock)
    RegisterCommand('qatime', function(_, args)
        if args[1] == 'off' then
            NetworkClearClockTimeOverride()
            print('[city_spawn] qatime: following the server clock again')
            return
        end
        local h, m = tonumber(args[1]), tonumber(args[2]) or 0
        if not h then
            print('[city_spawn] Usage: qatime <hour> [minute] | qatime off')
            return
        end
        NetworkOverrideClockTime(math.floor(h) % 24, math.floor(m) % 60, 0)
        print(('[city_spawn] qatime %02d:%02d'):format(math.floor(h) % 24, math.floor(m) % 60))
    end, false)

    -- QA weather, for comparing views in the same conditions: qaweather CLEAR | EXTRASUNNY | FOGGY ... | off
    RegisterCommand('qaweather', function(_, args)
        local kind = (args[1] or ''):upper()
        if kind == '' or kind == 'OFF' then
            ClearOverrideWeather()
            ClearWeatherTypePersist()
            TriggerEvent('nyc_atmosphere:resume', 'city_spawn_qaweather')
            print('[city_spawn] qaweather: back to the normal weather cycle')
            return
        end
        TriggerEvent('nyc_atmosphere:pause', 'city_spawn_qaweather')
        SetWeatherTypeOvertimePersist(kind, 0.0)
        SetWeatherTypeNowPersist(kind)
        SetOverrideWeather(kind)
        print('[city_spawn] qaweather ' .. kind)
    end, false)

    -- QA check of the city's road network (city_paths) and pedestrian navmesh (city_navmesh):
    -- qapath <x> <y>  finds the nearest road node to you and to (x, y), asks GTA for the driving
    -- distance between them over our path nodes, checks the navmesh around you, and sets a waypoint.
    RegisterCommand('qapath', function(_, args)
        local tx, ty = tonumber(args[1]), tonumber(args[2])
        if not (tx and ty) then
            print('[city_spawn] Usage: qapath <x> <y>')
            return
        end
        local p = GetEntityCoords(PlayerPedId())
        local minX, minY = math.min(p.x, tx) - 300.0, math.min(p.y, ty) - 300.0
        local maxX, maxY = math.max(p.x, tx) + 300.0, math.max(p.y, ty) + 300.0
        local deadline = GetGameTimer() + 8000
        while not AreNodesLoadedForArea(minX, minY, maxX, maxY) and GetGameTimer() < deadline do
            RequestPathNodesInAreaThisFrame(minX, minY, maxX, maxY)
            Wait(0)
        end
        local okA, a = GetClosestVehicleNode(p.x, p.y, p.z, 0, 3.0, 0)
        local okB, b = GetClosestVehicleNode(tx, ty, 30.0, 0, 3.0, 0)
        local dist = (okA and okB) and CalculateTravelDistanceBetweenPoints(a.x, a.y, a.z, b.x, b.y, b.z) or -1.0
        local navmesh = IsNavmeshLoadedInArea(p.x - 60.0, p.y - 60.0, p.z - 30.0, p.x + 60.0, p.y + 60.0, p.z + 60.0)
        SetNewWaypoint(tx, ty)
        print(('[city_spawn] qapath nodes loaded=%s | near you=%s (%.0f, %.0f, %.1f) | near target=%s (%.0f, %.0f, %.1f) | route distance=%.0f m (straight line %.0f m) | navmesh here=%s'):format(
            tostring(AreNodesLoadedForArea(minX, minY, maxX, maxY)), tostring(okA), a.x, a.y, a.z, tostring(okB), b.x, b.y, b.z,
            dist, #(vector2(p.x, p.y) - vector2(tx, ty)), tostring(navmesh)))
    end, false)

    -- QA camera: a free camera anywhere, with the world streamed around it, for map screenshots.
    -- qacam <x> <y> <z> [pitch] [heading] [fov]   e.g. qacam -200 0 900 -55 0
    -- qacam off
    RegisterCommand('qacam', function(_, args)
        if #args == 0 or args[1] == 'off' then
            if qaCam then
                RenderScriptCams(false, false, 0, true, true)
                DestroyCam(qaCam, false)
                qaCam = nil
            end
            ClearFocus()
            return
        end
        local x, y, z = tonumber(args[1]), tonumber(args[2]), tonumber(args[3])
        if not (x and y and z) then
            print('[city_spawn] Usage: qacam <x> <y> <z> [pitch] [heading] [fov] | qacam off')
            return
        end
        local pitch, heading, fov = tonumber(args[4]) or -45.0, tonumber(args[5]) or 0.0, tonumber(args[6]) or 60.0
        if not qaCam then qaCam = CreateCam('DEFAULT_SCRIPTED_CAMERA', true) end
        SetCamCoord(qaCam, x, y, z)
        SetCamRot(qaCam, pitch, 0.0, heading, 2)
        SetCamFov(qaCam, fov)
        SetFocusPosAndVel(x, y, z, 0.0, 0.0, 0.0)
        RenderScriptCams(true, false, 0, true, true)
        print(('[city_spawn] qacam at %.0f %.0f %.0f pitch %.0f heading %.0f'):format(x, y, z, pitch, heading))
    end, false)
end

if Config.EnableNoclipCommand then
    local function keyHeld(ctrl)
        return IsControlPressed(0, ctrl) or IsDisabledControlPressed(0, ctrl)
    end
    RegisterCommand('noclip', function()
        noclip = not noclip
        if qaCam then
            RenderScriptCams(false, false, 0, true, true)
            DestroyCam(qaCam, false)
            qaCam = nil
        end
        ClearFocus()
        SetPlayerControl(PlayerId(), true, 0)
        local ped = PlayerPedId()
        ClearPedTasksImmediately(ped)
        SetEntityCollision(ped, not noclip, not noclip)
        FreezeEntityPosition(ped, noclip)
        print('[city_spawn] Noclip: ' .. (noclip and 'ON (WASD + Space/Ctrl + Shift)' or 'OFF'))
    end, false)
    CreateThread(function()
        while true do
            if not noclip then Wait(250) else
                Wait(0)
                local ped = PlayerPedId()
                FreezeEntityPosition(ped, true)
                SetEntityCollision(ped, false, false)
                local cam = GetGameplayCamRot(2)
                local heading = math.rad(cam.z)
                local pitch = math.rad(cam.x)
                local forward = vector3(-math.sin(heading) * math.cos(pitch), math.cos(heading) * math.cos(pitch), math.sin(pitch))
                local right = vector3(math.cos(heading), math.sin(heading), 0.0)
                local pos = GetEntityCoords(ped)
                local move = vector3(0.0, 0.0, 0.0)
                if keyHeld(32) then move = move + forward end
                if keyHeld(33) then move = move - forward end
                if keyHeld(35) then move = move + right end
                if keyHeld(34) then move = move - right end
                if keyHeld(22) then move = move + vector3(0.0, 0.0, 1.0) end
                if keyHeld(36) then move = move - vector3(0.0, 0.0, 1.0) end
                local speed = keyHeld(21) and 4.0 or 1.0
                if #move > 0 then
                    SetEntityCoordsNoOffset(ped, pos.x + move.x * speed, pos.y + move.y * speed, pos.z + move.z * speed, true, true, true)
                end
            end
        end
    end)
end
