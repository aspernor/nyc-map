local function unloadAllVanillaIpls()
    for _, ipl in ipairs(Config.UnloadIpls or {}) do
        RemoveIpl(ipl)
    end
    local raw = LoadResourceFile(GetCurrentResourceName(), 'data/ipls.json')
    if raw then
        local ok, discovered = pcall(json.decode, raw)
        if ok and type(discovered) == 'table' then
            for _, ipl in ipairs(discovered) do
                RemoveIpl(ipl)
            end
        end
    end
end

CreateThread(function()
    -- Ensure artificial lights stay enabled for our own city lights (lodlights/distantlights are blanked via ymaps).
    if SetArtificialLightsState then
        pcall(SetArtificialLightsState, false)
    end

    local bounds = Config.WorldBounds
    ExtendWorldBoundaryForPlayer(bounds.minX, bounds.minY, 0.0)
    ExtendWorldBoundaryForPlayer(bounds.maxX, bounds.maxY, 0.0)

    LoadWaterFromPath(GetCurrentResourceName(), Config.WaterXmlFile)

    if Config.HideVanillaMap then
        -- Rockstar's built-in HeistIsland mapdata cullbox culls 6,021 vanilla mainland .ymap
        -- containers inside [-1000..8000, -8000..6200] at zero MapDataStore pool cost while
        -- leaving custom add-on city slices untouched.
        if SetMapdatacullboxEnabled then
            pcall(SetMapdatacullboxEnabled, 'HeistIsland', true)
            pcall(SetMapdatacullboxEnabled, 'heistisland', true)
        end
        unloadAllVanillaIpls()
    end

    if Config.SuppressVanillaAmbient then
        StartAudioScene('CHARACTER_CHANGE_IN_SKY_SCENE')
        SetAudioFlag('DisableFlightMusic', true)
        -- At night the game draws distant vehicle head/tail lights along its built-in Los Santos road
        -- data, not our city_paths: red/white dots all over NYC and a row along the old north coast
        -- highway (checked in game 2026-11-29; SetDistantCarsEnabled(false) did not remove them).
        DisableVehicleDistantlights(true)
        DistantCopCarSirens(false)
        SetGarbageTrucks(false)
        SetRandomBoats(false)
        SetCreateRandomCops(false)
        SetCreateRandomCopsNotOnScenarios(false)
        SetCreateRandomCopsOnScenarios(false)
    end

    local sessionIplsCleared = false
    while true do
        if Config.HideVanillaMap and not sessionIplsCleared and NetworkIsSessionStarted() then
            unloadAllVanillaIpls()
            sessionIplsCleared = true
        end
        if Config.DisableVanillaTrains then
            SetRandomTrains(false)
            SetTrainsForceDoorsOpen(false)
        end
        if Config.DisableVanillaBoats then
            SetRandomBoats(false)
        end
        if Config.SuppressVanillaAmbient then
            DisableVehicleDistantlights(true)
            DistantCopCarSirens(false)
            SetGarbageTrucks(false)
            SetRandomBoats(false)
            SetCreateRandomCops(false)
            SetCreateRandomCopsNotOnScenarios(false)
            SetCreateRandomCopsOnScenarios(false)
            SetPedPopulationBudget(0)
            SetVehiclePopulationBudget(0)
            SetScenarioTypeEnabled('WORLD_VEHICLE_GARBAGE_TRUCKS', false)
            SetScenarioTypeEnabled('WORLD_VEHICLE_POLICE_CAR', false)
            SetScenarioTypeEnabled('WORLD_VEHICLE_HELI', false)
            SetScenarioTypeEnabled('WORLD_VEHICLE_MILITARY_PLANES_BIG', false)
            SetScenarioGroupEnabled('LSA_01', false)
            SetScenarioGroupEnabled('LSA_02', false)
            SetScenarioGroupEnabled('LSA_03', false)
            SetAmbientVehicleRangeMultiplierThisFrame(0.0)
            SetParkedVehicleDensityMultiplierThisFrame(0.0)
            SetVehicleDensityMultiplierThisFrame(0.0)
            SetRandomVehicleDensityMultiplierThisFrame(0.0)
            SetPedDensityMultiplierThisFrame(0.0)
            SetScenarioPedDensityMultiplierThisFrame(0.0, 0.0)
            if Config.ClearVanillaStaticEmitters then
                SetStaticEmitterEnabled('LOS_SANTOS_VANILLA', false)
                SetStaticEmitterEnabled('LOS_SANTOS_VANILLA_AMBIENCE', false)
            end
        end
        if Config.DisableVanillaDispatch then
            for service = 1, 15 do
                EnableDispatchService(service, false)
            end
            SetDispatchCopsForPlayer(PlayerId(), false)
        end
        Wait(1000)
    end
end)
