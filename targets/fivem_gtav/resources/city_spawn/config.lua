Config = {}
local function spawnNumber(name, fallback)
    local value = tonumber(GetConvar(name, ''))
    return value or fallback
end

-- Keep the reusable city defaults, while permitting a staged QA slice to set
-- replicated ``city_spawn_*`` convars in server.cfg.  This avoids spawning a
-- remote-coordinate map test inside Los Santos.
Config.DefaultSpawn = {
    x = spawnNumber('city_spawn_x', -244.9),
    y = spawnNumber('city_spawn_y', 135.8),
    z = spawnNumber('city_spawn_z', 20.0),
    heading = spawnNumber('city_spawn_heading', 160.0),
    label = GetConvar('city_spawn_label', 'Midtown Plaza'),
}
Config.EnableNoclipCommand = true
Config.EnableTpCommand = true
Config.Model = 'a_m_y_hipster_01'
Config.CustomTextEntries = {
    ['CITY_MAIN'] = 'Metro City', ['MIDT'] = 'Midtown', ['FIDI'] = 'Financial District',
    ['HARL'] = 'Harlem', ['BRKL'] = 'Brooklyn', ['BRNX'] = 'Bronx', ['QUNS'] = 'Queens'
}
