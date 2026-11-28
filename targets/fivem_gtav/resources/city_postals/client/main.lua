local postalData = LoadResourceFile(GetCurrentResourceName(), 'data/postals.json')
local postals = postalData and json.decode(postalData) or {}

RegisterCommand('postal', function(_, args)
    local requested = args[1]
    if not requested then
        TriggerEvent('chat:addMessage', { args = { 'Postal', 'Usage: /postal <code>' } })
        return
    end
    for _, postal in ipairs(postals) do
        if postal.code == requested then
            SetNewWaypoint(postal.x + 0.0, postal.y + 0.0)
            TriggerEvent('chat:addMessage', { args = { 'Postal', ('Waypoint set for %s (%s).'):format(postal.code, postal.area) } })
            return
        end
    end
    TriggerEvent('chat:addMessage', { args = { 'Postal', 'Postal code not found.' } })
end, false)

exports('getNearestPostal', function(coords)
    if not coords then return nil end
    local nearest, nearestDistance
    for _, postal in ipairs(postals) do
        local dx, dy = postal.x - coords.x, postal.y - coords.y
        local distance = dx * dx + dy * dy
        if not nearestDistance or distance < nearestDistance then
            nearest, nearestDistance = postal, distance
        end
    end
    return nearest
end)
