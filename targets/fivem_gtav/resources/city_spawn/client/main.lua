local spawnPresets = {}
local spawnedOnce = false
local noclip = false
local noclipSpeed = 1.0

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

function spawnAt(x, y, z, heading, label)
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
    RenderScriptCams(false, false, 0, true, true)
    DestroyAllCams(true)

    RequestCollisionAtCoord(x, y, z)
    FreezeEntityPosition(ped, true)
    SetEntityCoordsNoOffset(ped, x, y, z, false, false, false)
    SetEntityHeading(ped, heading or 0.0)

    local deadline = GetGameTimer() + 4000
    while GetGameTimer() < deadline do
        RequestCollisionAtCoord(x, y, z)
        if HasCollisionLoadedAroundEntity(ped) then break end
        Wait(50)
    end
    local found, groundZ = GetGroundZFor_3dCoord(x + 0.0, y + 0.0, z + 120.0, false)
    local finalZ = found and (groundZ + 1.0) or z
    SetEntityCoordsNoOffset(ped, x, y, finalZ, false, false, false)
    FreezeEntityPosition(ped, noclip)
    SetEntityCollision(ped, not noclip, not noclip)
    if IsScreenFadedOut() or IsScreenFadingOut() then
        DoScreenFadeIn(250)
    end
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
            if x and y then local p=GetEntityCoords(PlayerPedId()); spawnAt(x,y,z or p.z,GetEntityHeading(PlayerPedId()), 'custom'); return end
        end
        print('[city_spawn] Usage: tp <id> or tp <x> <y> [z]')
        TriggerEvent('chat:addMessage', { args = { 'Teleport', 'Usage: /tp <id> or /tp <x> <y> [z]' } })
    end, false)
end

if Config.EnableNoclipCommand then
    RegisterCommand('noclip', function()
        noclip = not noclip
        local ped = PlayerPedId()
        SetEntityCollision(ped, not noclip, not noclip)
        FreezeEntityPosition(ped, noclip)
        print('[city_spawn] Noclip: ' .. (noclip and 'ON (WASD + Space/Ctrl + Shift)' or 'OFF'))
    end, false)
    CreateThread(function()
        while true do
            if not noclip then Wait(250) else
                Wait(0)
                local ped=PlayerPedId(); local cam=GetGameplayCamRot(2); local heading=math.rad(cam.z); local pitch=math.rad(cam.x)
                local forward=vector3(-math.sin(heading)*math.cos(pitch),math.cos(heading)*math.cos(pitch),math.sin(pitch))
                local right=vector3(math.cos(heading),math.sin(heading),0.0); local pos=GetEntityCoords(ped); local move=vector3(0,0,0)
                if IsControlPressed(0,32) then move=move+forward end; if IsControlPressed(0,33) then move=move-forward end
                if IsControlPressed(0,35) then move=move+right end; if IsControlPressed(0,34) then move=move-right end
                if IsControlPressed(0,22) then move=move+vector3(0,0,1) end; if IsControlPressed(0,36) then move=move-vector3(0,0,1) end
                local speed=IsControlPressed(0,21) and 4.0 or 1.0
                if #move > 0 then SetEntityCoordsNoOffset(ped,pos.x+move.x*speed,pos.y+move.y*speed,pos.z+move.z*speed,true,true,true) end
            end
        end
    end)
end
