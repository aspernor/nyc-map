CreateThread(function()
    local bounds = Config.WorldBounds
    ExtendWorldBoundaryForPlayer(bounds.minX, bounds.minY, 0.0)
    ExtendWorldBoundaryForPlayer(bounds.maxX, bounds.maxY, 0.0)

    LoadWaterFromPath(GetCurrentResourceName(), Config.WaterXmlFile)

    for _, ipl in ipairs(Config.UnloadIpls or {}) do
        RemoveIpl(ipl)
    end

    while true do
        if Config.DisableVanillaTrains then
            SetRandomTrains(false)
            SetTrainsForceDoorsOpen(false)
        end
        if Config.DisableVanillaBoats then
            SetRandomBoats(false)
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
