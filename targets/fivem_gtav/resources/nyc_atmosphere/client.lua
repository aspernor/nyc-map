-- NYC / Liberty City runtime atmosphere & colour-grade controller (`/nycaura`).
--
-- Builds script timecycle modifiers with CreateTimecycleModifier + SetTimecycleModifierVar, applies the
-- active preset once the player has actually spawned, and keeps it applied with a 1 s watchdog:
--   * the timecycle modifier is re-applied whenever GetTimecycleModifierIndex() no longer matches
--     (cleared by the game, another script, an MLO transition or a scripted QA camera);
--   * the preset weather is held with SetOverrideWeather and re-asserted if network weather sync or
--     another resource changes it.
-- `/nycaura off` disables the watchdog (nothing is re-applied until `/nycaura <preset>`).
-- QA resources that need their own weather can suspend weather enforcement (the modifier watchdog
-- keeps running, so a scripted QA camera never leaves the scene un-graded):
--   TriggerEvent('nyc_atmosphere:pause')  /  TriggerEvent('nyc_atmosphere:resume')
--   exports.nyc_atmosphere:pause()        /  exports.nyc_atmosphere:resume()

local WATCHDOG_MS = 1000

-- Every var name below exists in the GTA V timecycle var table (checked against the game's
-- timecycle_mods_*.xml and w_*.xml). Values are { value1, value2 } as SetTimecycleModifierVar expects.
local PRESETS = {
    -- Overcast Midtown / Harlem concrete & grey skyline haze
    nyc_overcast = {
        weather = 'OVERCAST',
        strength = 0.88,
        vars = {
            postfx_desaturation               = { 0.34, 0.0 },
            postfx_exposure                   = { -0.18, 0.0 },
            postfx_intensity_bloom            = { 0.14, 0.0 },
            postfx_bright_pass_thresh         = { 1.35, 0.0 },
            fog_start                         = { 70.0, 70.0 },
            fog_near_col_r                    = { 0.54, 0.0 },
            fog_near_col_g                    = { 0.56, 0.0 },
            fog_near_col_b                    = { 0.60, 0.0 },
            light_dir_col_r                   = { 0.78, 0.80 },
            light_dir_col_g                   = { 0.80, 0.80 },
            light_dir_col_b                   = { 0.84, 0.80 },
            light_natural_amb_down_col_r      = { 0.40, 0.0 },
            light_natural_amb_down_col_g      = { 0.42, 0.0 },
            light_natural_amb_down_col_b      = { 0.46, 0.0 },
            sky_zenith_col_r                  = { 0.48, 0.0 },
            sky_zenith_col_g                  = { 0.50, 0.0 },
            sky_zenith_col_b                  = { 0.55, 0.0 },
        },
    },
    -- Heavier muted olive-grey smog & deep urban grime
    lc_grime = {
        weather = 'CLOUDS',
        strength = 0.92,
        vars = {
            postfx_desaturation               = { 0.44, 0.0 },
            postfx_exposure                   = { -0.24, 0.0 },
            postfx_intensity_bloom            = { 0.12, 0.0 },
            postfx_bright_pass_thresh         = { 1.45, 0.0 },
            fog_start                         = { 55.0, 55.0 },
            fog_near_col_r                    = { 0.56, 0.0 },
            fog_near_col_g                    = { 0.55, 0.0 },
            fog_near_col_b                    = { 0.49, 0.0 },
            light_dir_col_r                   = { 0.80, 0.80 },
            light_dir_col_g                   = { 0.78, 0.80 },
            light_dir_col_b                   = { 0.72, 0.80 },
            light_natural_amb_down_col_r      = { 0.36, 0.0 },
            light_natural_amb_down_col_g      = { 0.36, 0.0 },
            light_natural_amb_down_col_b      = { 0.34, 0.0 },
            sky_zenith_col_r                  = { 0.50, 0.0 },
            sky_zenith_col_g                  = { 0.50, 0.0 },
            sky_zenith_col_b                  = { 0.45, 0.0 },
        },
    },
    -- Wet rainy East Coast gloom
    nyc_rain = {
        weather = 'RAIN',
        strength = 0.90,
        vars = {
            postfx_desaturation               = { 0.38, 0.0 },
            postfx_exposure                   = { -0.22, 0.0 },
            postfx_intensity_bloom            = { 0.18, 0.0 },
            fog_start                         = { 45.0, 45.0 },
            fog_near_col_r                    = { 0.42, 0.0 },
            fog_near_col_g                    = { 0.45, 0.0 },
            fog_near_col_b                    = { 0.50, 0.0 },
            light_dir_col_r                   = { 0.65, 0.80 },
            light_dir_col_g                   = { 0.68, 0.80 },
            light_dir_col_b                   = { 0.74, 0.80 },
            light_natural_amb_down_col_r      = { 0.32, 0.0 },
            light_natural_amb_down_col_g      = { 0.35, 0.0 },
            light_natural_amb_down_col_b      = { 0.40, 0.0 },
        },
    },
}

local WEATHER_NAMES = {
    'EXTRASUNNY', 'CLEAR', 'NEUTRAL', 'SMOG', 'FOGGY', 'OVERCAST', 'CLOUDS', 'CLEARING',
    'RAIN', 'THUNDER', 'SNOW', 'BLIZZARD', 'SNOWLIGHT', 'XMAS', 'HALLOWEEN',
}

local state = {
    enabled = true,           -- false after `/nycaura off`
    preset = 'nyc_overcast',
    strength = nil,           -- nil -> preset default
    pausedBy = {},            -- resource name -> true while a QA tool owns weather/time
    spawned = false,
    modIndex = {},            -- preset name -> timecycle modifier index
    badVars = {},             -- "preset.var" strings the game refused
    reapplies = 0,
    weatherReasserts = 0,
    lastReason = 'none',
}

local function chat(msg)
    TriggerEvent('chat:addMessage', { args = { '[NYC Aura]', msg } })
end

local function weatherName(hash)
    for _, w in ipairs(WEATHER_NAMES) do
        if GetHashKey(w) == hash then return w end
    end
    return ('0x%08X'):format(hash & 0xFFFFFFFF)
end

local function isPaused()
    return next(state.pausedBy) ~= nil
end

-- Create the modifier once (CreateTimecycleModifier fails for an existing name) and (re)write its vars.
local function buildModifier(name, vars)
    local okIdx, idx = pcall(GetTimecycleModifierIndexByName, name)
    if not okIdx or idx == nil or idx < 0 then
        idx = CreateTimecycleModifier(name)
    end
    for varName, pair in pairs(vars) do
        local ok = pcall(SetTimecycleModifierVar, name, varName, pair[1] + 0.0, pair[2] + 0.0)
        if not ok then
            state.badVars[#state.badVars + 1] = name .. '.' .. varName
        end
    end
    state.modIndex[name] = idx
    return idx
end

local function presetStrength()
    local p = PRESETS[state.preset]
    return tonumber(state.strength) or (p and p.strength) or 1.0
end

local function applyModifier(reason)
    local p = PRESETS[state.preset]
    if not p then return end
    if (state.modIndex[state.preset] or -1) < 0 then
        buildModifier(state.preset, p.vars)
    end
    SetTimecycleModifier(state.preset)
    SetTimecycleModifierStrength(presetStrength())
    state.lastReason = reason
end

local function applyWeather()
    local p = PRESETS[state.preset]
    if not (p and p.weather) then return end
    SetWeatherTypeOvertimePersist(p.weather, 0.0)
    SetWeatherTypePersist(p.weather)
    SetWeatherTypeNowPersist(p.weather)
    SetWeatherTypeNow(p.weather)
    SetOverrideWeather(p.weather)
end

local function applyAll(reason)
    applyModifier(reason)
    if not isPaused() then applyWeather() end
end

local function disable()
    state.enabled = false
    ClearTimecycleModifier()
    ClearOverrideWeather()
    ClearWeatherTypePersist()
    chat('Cleared (vanilla Los Santos). Watchdog idle until /nycaura <preset>.')
end

local function printStatus()
    local p = PRESETS[state.preset]
    local cur = GetTimecycleModifierIndex()
    local want = state.modIndex[state.preset] or -1
    local okName, curName = pcall(GetTimecycleModifierNameByIndex, cur)
    local lines = {
        ('enabled=%s paused=%s spawned=%s'):format(tostring(state.enabled), tostring(isPaused()), tostring(state.spawned)),
        ('preset=%s strength=%.2f'):format(state.preset, presetStrength()),
        ('modifier index: active=%d expected=%d (%s)'):format(cur, want, (okName and curName) or 'n/a'),
        ('weather: want=%s now=%s next=%s'):format(
            (p and p.weather) or 'keep', weatherName(GetPrevWeatherTypeHashName()), weatherName(GetNextWeatherTypeHashName())),
        ('watchdog: modifier re-applies=%d weather re-asserts=%d last=%s'):format(state.reapplies, state.weatherReasserts, state.lastReason),
    }
    if #state.badVars > 0 then
        lines[#lines + 1] = 'rejected vars: ' .. table.concat(state.badVars, ', ')
    end
    for _, l in ipairs(lines) do
        chat(l)
        print('[nyc_atmosphere] ' .. l)
    end
end

local function selectPreset(name, strength)
    if not PRESETS[name] then
        chat('Presets: nyc_overcast | lc_grime | nyc_rain | off | status')
        return
    end
    state.enabled = true
    state.preset = name
    state.strength = tonumber(strength)
    state.pausedBy['nycweather'] = nil
    applyAll('command')
    local p = PRESETS[name]
    chat(('Applied %s (strength=%.2f, weather=%s)'):format(name, presetStrength(), p.weather or 'keep'))
end

-- Build every preset as soon as the client script loads, but only apply once the player has spawned:
-- anything applied during the loading screen is replaced by session weather sync and the spawn.
CreateThread(function()
    for name, p in pairs(PRESETS) do
        buildModifier(name, p.vars)
    end
    while not NetworkIsSessionStarted() or GetIsLoadingScreenActive() or not DoesEntityExist(PlayerPedId()) do
        Wait(250)
    end
    Wait(1000)
    state.spawned = true
    if state.enabled then applyAll('spawn') end
end)

AddEventHandler('playerSpawned', function()
    state.spawned = true
    if state.enabled then
        SetTimeout(500, function() if state.enabled then applyAll('playerSpawned') end end)
    end
end)

-- Watchdog: re-apply only what drifted; never fights `/nycaura off`, and leaves weather alone while paused.
CreateThread(function()
    while true do
        Wait(WATCHDOG_MS)
        if state.enabled and state.spawned then
            local want = state.modIndex[state.preset] or -1
            if want < 0 or GetTimecycleModifierIndex() ~= want then
                state.reapplies = state.reapplies + 1
                applyModifier('watchdog:modifier')
            end
            local p = PRESETS[state.preset]
            if not isPaused() and p and p.weather and GetPrevWeatherTypeHashName() ~= GetHashKey(p.weather) then
                state.weatherReasserts = state.weatherReasserts + 1
                state.lastReason = 'watchdog:weather'
                applyWeather()
            end
        end
    end
end)

local function pause(owner)
    state.pausedBy[owner or 'unknown'] = true
end

local function resume(owner)
    state.pausedBy[owner or 'unknown'] = nil
    if state.enabled and state.spawned and not isPaused() then
        applyAll('resume')
    end
end

AddEventHandler('nyc_atmosphere:pause', function(owner) pause(owner or GetInvokingResource()) end)
AddEventHandler('nyc_atmosphere:resume', function(owner) resume(owner or GetInvokingResource()) end)
exports('pause', function() pause(GetInvokingResource()) end)
exports('resume', function() resume(GetInvokingResource()) end)
exports('status', function()
    return {
        enabled = state.enabled, preset = state.preset, strength = presetStrength(), paused = isPaused(),
        active_index = GetTimecycleModifierIndex(), expected_index = state.modIndex[state.preset] or -1,
    }
end)

RegisterCommand('nycaura', function(_, args)
    local cmd = args[1] or 'nyc_overcast'
    if cmd == 'off' then
        disable()
    elseif cmd == 'status' then
        printStatus()
    else
        selectPreset(cmd, args[2])
    end
end, false)

RegisterCommand('nyctime', function(_, args)
    local h = math.max(0, math.min(23, tonumber(args[1]) or 14))
    local m = math.max(0, math.min(59, tonumber(args[2]) or 0))
    NetworkOverrideClockTime(h, m, 0)
    chat(('Time set to %02d:%02d'):format(h, m))
end, false)

RegisterCommand('nycweather', function(_, args)
    -- A manual weather pick pauses aura weather enforcement until `/nycaura <preset>` or resume
    local w = string.upper(args[1] or 'OVERCAST')
    pause('nycweather')
    SetWeatherTypeOvertimePersist(w, 0.0)
    SetWeatherTypeNowPersist(w)
    SetOverrideWeather(w)
    chat('Weather set to ' .. w .. ' (aura enforcement paused; /nycaura <preset> to resume)')
end, false)
