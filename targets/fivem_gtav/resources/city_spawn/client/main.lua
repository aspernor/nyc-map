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

function spawnAt(x, y, z, heading)
    local model = loadModel(Config.Model)
    if model then SetPlayerModel(PlayerId(), model); SetModelAsNoLongerNeeded(model) end
    local ped = PlayerPedId()
    RequestCollisionAtCoord(x, y, z)
    FreezeEntityPosition(ped, true)
    SetEntityCoordsNoOffset(ped, x, y, z, false, false, false)
    SetEntityHeading(ped, heading or 0.0)
    local deadline = GetGameTimer() + 4000
    while GetGameTimer() < deadline do
        RequestCollisionAtCoord(x, y, z)
        if HasCollisionLoadedAroundEntity(ped) then break end
        local found, groundZ = GetGroundZFor_3dCoord(x, y, z + 80.0, false)
        if found then SetEntityCoordsNoOffset(ped, x, y, groundZ + 1.0, false, false, false) end
        Wait(50)
    end
    FreezeEntityPosition(ped, false)
    return true
end

local function initialSpawn()
    if spawnedOnce or not NetworkIsSessionStarted() then return end
    spawnedOnce = true
    local s = Config.DefaultSpawn
    spawnAt(s.x, s.y, s.z, s.heading)
end

AddEventHandler('playerSpawned', initialSpawn)
AddEventHandler('onClientResourceStart', function(resource)
    if resource ~= GetCurrentResourceName() then return end
    CreateThread(function() while not NetworkIsSessionStarted() do Wait(250) end; initialSpawn() end)
end)

RegisterCommand('spawns', function()
    local ids = {}; for _, s in ipairs(spawnPresets) do ids[#ids + 1] = s.id end
    TriggerEvent('chat:addMessage', { args = { 'Spawns', table.concat(ids, ', ') } })
end, false)

RegisterCommand('coords', function()
    local p = GetEntityCoords(PlayerPedId()); local h = GetEntityHeading(PlayerPedId())
    local line = ('x=%.2f, y=%.2f, z=%.2f, heading=%.2f'):format(p.x,p.y,p.z,h)
    print(line); TriggerEvent('chat:addMessage', { args = { 'Coordinates', line } })
end, false)

if Config.EnableTpCommand then
    RegisterCommand('tp', function(_, args)
        if #args == 1 then
            for _, s in ipairs(spawnPresets) do if s.id == args[1] then spawnAt(s.x,s.y,s.z,s.heading); return end end
            TriggerEvent('chat:addMessage', { args = { 'Teleport', 'Unknown preset id.' } }); return
        end
        if #args >= 2 then
            local x,y,z=tonumber(args[1]),tonumber(args[2]),tonumber(args[3])
            if x and y then local p=GetEntityCoords(PlayerPedId()); spawnAt(x,y,z or p.z,GetEntityHeading(PlayerPedId())); return end
        end
        TriggerEvent('chat:addMessage', { args = { 'Teleport', 'Usage: /tp <id> or /tp <x> <y> [z]' } })
    end, false)
end

if Config.EnableNoclipCommand then
    RegisterCommand('noclip', function() noclip = not noclip; SetEntityCollision(PlayerPedId(), not noclip, not noclip); FreezeEntityPosition(PlayerPedId(), noclip) end, false)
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
