local SLOTS = {
    ["bx_rpt"] = { x = 1276.50, y = 2713.60, z = 7.50, wave = 1 },
    ["bx_highbridge"] = { x = 1118.70, y = 2218.50, z = 8.70, wave = 1 },
    ["bx_sevside_187"] = { x = 1825.70, y = 2776.20, z = 7.90, wave = 1 },
    ["bx_courtlandt"] = { x = 1202.20, y = 1770.40, z = 4.50, wave = 1 },
    ["bx_mott_haven"] = { x = 1129.90, y = 1518.10, z = 4.00, wave = 1 },
    ["bx_monterey"] = { x = 1736.40, y = 2496.60, z = 8.00, wave = 1 },
    ["mn_sugar_hill"] = { x = 668.00, y = 1940.00, z = 9.20, wave = 1 },
    ["mn_polo_grounds"] = { x = 729.80, y = 2119.50, z = 3.10, wave = 1 },
    ["mn_grant"] = { x = 408.50, y = 1554.60, z = 3.90, wave = 1 },
    ["mn_wagner"] = { x = 778.80, y = 1239.20, z = 2.70, wave = 1 },
    ["mn_taft"] = { x = 649.50, y = 1126.00, z = 3.30, wave = 1 },
    ["bk_brownsville"] = { x = 898.50, y = -2296.10, z = 4.20, wave = 1 },
    ["bk_canarsie"] = { x = 951.30, y = -2637.90, z = 2.90, wave = 1 },
    ["bk_flatbush"] = { x = 192.40, y = -2539.80, z = 5.10, wave = 1 },
    ["bk_bedstuy_marcy"] = { x = 257.60, y = -1674.20, z = 2.90, wave = 1 },
    ["bk_east_ny_pink"] = { x = 1446.30, y = -2201.80, z = 2.70, wave = 1 },
    ["qn_queensbridge"] = { x = 575.70, y = -114.40, z = 2.70, wave = 1 },
    ["qn_south_jamaica"] = { x = 1169.00, y = -364.30, z = 6.00, wave = 1 },
    ["bx_gun_hill"] = { x = 2264.20, y = 3149.80, z = 10.00, wave = 2 },
    ["bx_edenwald"] = { x = 2386.40, y = 2936.10, z = 9.50, wave = 2 },
    ["bx_forest"] = { x = 1463.60, y = 1990.80, z = 5.80, wave = 2 },
    ["bx_st_marys"] = { x = 1365.30, y = 1571.40, z = 4.40, wave = 2 },
    ["mn_st_nicholas"] = { x = 600.00, y = 1541.20, z = 3.70, wave = 2 },
    ["mn_jefferson"] = { x = 799.90, y = 1106.20, z = 2.70, wave = 2 },
    ["mn_smith"] = { x = -527.80, y = -1164.70, z = 3.70, wave = 2 },
    ["mn_baruch"] = { x = -130.60, y = -1011.70, z = 3.30, wave = 2 },
    ["bk_howard"] = { x = 867.10, y = -2106.30, z = 5.80, wave = 2 },
    ["bk_breukelen"] = { x = 1110.00, y = -2596.60, z = 2.70, wave = 2 },
    ["bk_red_hook"] = { x = -693.40, y = -2286.10, z = 2.70, wave = 2 },
    ["bk_coney_island_surfside"] = { x = -126.80, y = -2946.10, z = 2.70, wave = 2 },
    ["qn_ravenswood"] = { x = 666.80, y = 59.20, z = 2.80, wave = 2 },
    ["qn_astoria"] = { x = 769.00, y = 217.60, z = 2.90, wave = 2 },
    ["si_park_hill"] = { x = -2311.10, y = -3204.30, z = 7.30, wave = 2 },
    ["si_stapleton"] = { x = -2167.90, y = -3156.70, z = 2.70, wave = 2 },
}

local function notify(msg)
    TriggerEvent('chat:addMessage', { color = { 80, 210, 255 }, args = { 'NYC QA', msg } })
end

RegisterCommand('slots', function()
    local ids = {}
    for k, v in pairs(SLOTS) do
        if v.wave == 1 then ids[#ids + 1] = k end
    end
    table.sort(ids)
    notify('Wave 1 (' .. #ids .. '): ' .. table.concat(ids, ', '))
end, false)

RegisterCommand('tp', function(_, args)
    local id = args[1]
    local target = id and SLOTS[id]
    if not target then
        notify('Usage: /tp <slot_id>  (run /slots to list)')
        return
    end
    local ped = PlayerPedId()
    local ent = IsPedInAnyVehicle(ped, false) and GetVehiclePedIsIn(ped, false) or ped
    FreezeEntityPosition(ent, true)
    RequestCollisionAtCoord(target.x, target.y, target.z)
    SetEntityCoordsNoOffset(ent, target.x, target.y, target.z + 1.0, false, false, false)

    local deadline = GetGameTimer() + 3000
    while not HasCollisionLoadedAroundEntity(ent) and GetGameTimer() < deadline do
        Wait(50)
    end
    local found, gz = GetGroundZFor_3dCoord(target.x, target.y, target.z + 40.0, false)
    if found then
        SetEntityCoordsNoOffset(ent, target.x, target.y, gz + 1.2, false, false, false)
    end
    FreezeEntityPosition(ent, false)
    notify(string.format('Teleported to %s (%.1f, %.1f, %.1f)', id, target.x, target.y, found and gz or target.z))
end, false)

RegisterCommand('car', function(_, args)
    local model = args[1] or 'sultanrs' -- use /car pounder for 4.6m clearance tests
    local hash = GetHashKey(model)
    if not IsModelInCdimage(hash) or not IsModelAVehicle(hash) then
        notify('Invalid vehicle model: ' .. model)
        return
    end
    RequestModel(hash)
    while not HasModelLoaded(hash) do Wait(10) end
    local ped = PlayerPedId()
    local pos = GetEntityCoords(ped)
    local veh = CreateVehicle(hash, pos.x, pos.y, pos.z + 0.5, GetEntityHeading(ped), true, false)
    SetPedIntoVehicle(ped, veh, -1)
    SetModelAsNoLongerNeeded(hash)
    notify('Spawned ' .. model)
end, false)

RegisterCommand('env', function(_, args)
    local mode = (args[1] or 'day'):lower()
    TriggerEvent('nyc_atmosphere:pause', 'nyc_qa_tools_env')  -- `/nycaura <preset>` resumes the NYC look
    if mode == 'night' then
        NetworkOverrideClockTime(23, 0, 0)
        SetWeatherTypeNowPersist('CLEAR')
    elseif mode == 'rain' then
        NetworkOverrideClockTime(21, 30, 0)
        SetWeatherTypeNowPersist('RAIN')
    else
        NetworkOverrideClockTime(13, 0, 0)
        SetWeatherTypeNowPersist('EXTRASUNNY')
    end
    notify('Environment set to ' .. mode)
end, false)
