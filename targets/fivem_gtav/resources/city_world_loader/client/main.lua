CreateThread(function()
    local bounds = Config.WorldBounds
    ExtendWorldBoundaryForPlayer(bounds.minX, bounds.minY, 0.0)
    ExtendWorldBoundaryForPlayer(bounds.maxX, bounds.maxY, 0.0)

    LoadWaterFromPath(GetCurrentResourceName(), Config.WaterXmlFile)

    if Config.HideVanillaMap then
        for _, ipl in ipairs(Config.UnloadIpls or {}) do
            RemoveIpl(ipl)
        end
    end

    if Config.SuppressVanillaAmbient then
        StartAudioScene('CHARACTER_CHANGE_IN_SKY_SCENE')
        SetAudioFlag('LoadMPData', true)
        SetAudioFlag('DisableFlightMusic', true)
        DistantCopCarSirens(false)
        SetGarbageTrucks(false)
        SetRandomBoats(false)
        SetCreateRandomCops(false)
        SetCreateRandomCopsNotOnScenarios(false)
        SetCreateRandomCopsOnScenarios(false)
    end

    while true do
        if Config.DisableVanillaTrains then
            SetRandomTrains(false)
            SetTrainsForceDoorsOpen(false)
        end
        if Config.DisableVanillaBoats then
            SetRandomBoats(false)
        end
        if Config.SuppressVanillaAmbient then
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
