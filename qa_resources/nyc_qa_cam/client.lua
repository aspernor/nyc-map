local capturing = false

local function notify(msg)
    TriggerEvent('chat:addMessage', { color = { 80, 220, 255 }, args = { 'QA CAM', msg } })
end

RegisterCommand('qacapture', function(_, args)
    if capturing then
        notify('Capture already running...')
        return
    end
    capturing = true
    local tag = (args[1] and args[1]:gsub('[^%w_%-]', '')) or ('spot_' .. tostring(GetGameTimer()))

    CreateThread(function()
        local ped = PlayerPedId()
        local p = GetEntityCoords(ped)
        local h = GetEntityHeading(ped)
        local rad = math.rad(h)

        -- GTA V forward (+Y at h=0) and right (+X at h=0) unit vectors
        local fx, fy = -math.sin(rad), math.cos(rad)
        local rx, ry = math.cos(rad), math.sin(rad)

        local function rel(fwd, right, up)
            return vector3(p.x + fx * fwd + rx * right, p.y + fy * fwd + ry * right, p.z + up)
        end

        local shots = {
            { name = '01_street_day',     pos = rel(0, 0, 1.65),     look = rel(28, 0, 2.2),     fov = 55.0, hr = 13, wx = 'EXTRASUNNY', label = 'Day Street Eye-Level (Scale & Props)' },
            { name = '02_curb_wall_seam', pos = rel(-2, 1.5, 0.75),  look = rel(7, 7.5, -0.2),   fov = 50.0, hr = 13, wx = 'EXTRASUNNY', label = 'Low Curb & Wall Seam (AO & Bevels)' },
            { name = '03_road_uv_scale',  pos = rel(0, 0, 2.6),      look = rel(7.5, 0, -0.3),   fov = 50.0, hr = 13, wx = 'EXTRASUNNY', label = 'Asphalt & Road UV Scale / Decals' },
            { name = '04_facade_left',    pos = rel(0, 4.5, 3.8),    look = rel(8, -14, 7.0),    fov = 52.0, hr = 14, wx = 'EXTRASUNNY', label = 'Left Facade (Brick, Windows, Cornice)' },
            { name = '05_facade_right',   pos = rel(0, -4.5, 3.8),   look = rel(8, 14, 7.0),     fov = 52.0, hr = 14, wx = 'EXTRASUNNY', label = 'Right Facade (Brick, Windows, Cornice)' },
            { name = '06_block_45deg',    pos = rel(-34, -10, 28.0), look = rel(8, 0, 4.0),      fov = 52.0, hr = 15, wx = 'EXTRASUNNY', label = '45-Deg Block Overview (Roofs & Density)' },
            { name = '07_night_lights',   pos = rel(-4, 0, 2.1),     look = rel(28, 0, 3.0),     fov = 55.0, hr = 23, wx = 'CLEAR',      label = 'Night 2dfx Streetlights & Emissives' },
            { name = '08_rain_pbr',       pos = rel(-2, 0, 1.7),     look = rel(22, 1.5, 0.6),   fov = 55.0, hr = 17, wx = 'RAIN',       label = 'Rain Wetness & Specular / Normal PBR' },
        }

        local origHr, origMin = GetClockHours(), GetClockMinutes()
        local runId = tostring(GetGameTimer())

        DisplayHud(false)
        DisplayRadar(false)
        SetEntityVisible(ped, false, false)
        FreezeEntityPosition(ped, true)

        TriggerEvent('nyc_atmosphere:pause', 'nyc_qa_cam')
        local cam = CreateCam('DEFAULT_SCRIPTED_CAMERA', true)
        RenderScriptCams(true, false, 0, true, false)

        for i, s in ipairs(shots) do
            NetworkOverrideClockTime(s.hr, 0, 0)
            SetWeatherTypeNowPersist(s.wx)
            SetCamCoord(cam, s.pos.x, s.pos.y, s.pos.z)
            PointCamAtCoord(cam, s.look.x, s.look.y, s.look.z)
            SetCamFov(cam, s.fov)

            -- Wait for exposure adaptation & LODs to settle
            Wait(i >= 7 and 1800 or 1200)

            TriggerServerEvent('nyc_qa_cam:trigger', {
                status = 'SNAP',
                run_id = runId,
                tag = tag,
                seq = i,
                total = #shots,
                name = s.name,
                label = s.label,
                coords = { x = p.x, y = p.y, z = p.z, h = h }
            })
            Wait(600)
        end

        TriggerServerEvent('nyc_qa_cam:trigger', {
            status = 'DONE',
            run_id = runId,
            tag = tag,
            seq = #shots + 1,
            total = #shots
        })

        RenderScriptCams(false, false, 0, true, false)
        DestroyCam(cam, false)
        FreezeEntityPosition(ped, false)
        SetEntityVisible(ped, true, false)
        DisplayHud(true)
        DisplayRadar(true)
        NetworkOverrideClockTime(origHr, origMin, 0)
        -- Hand weather back to nyc_atmosphere (previously forced EXTRASUNNY and dropped the NYC aura)
        ClearOverrideWeather()
        ClearWeatherTypePersist()
        TriggerEvent('nyc_atmosphere:resume', 'nyc_qa_cam')

        capturing = false
        notify('Captured 8 shots for [' .. tag .. '] -> check qa_shots folder!')
    end)
end, false)
