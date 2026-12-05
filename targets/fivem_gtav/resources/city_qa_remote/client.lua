local pendingCapture = {}
local hideHudActive = false

-- Map QA needs comparable frames.  A capture can otherwise land in rain,
-- dawn, or the high-altitude haze layer and make valid geometry look missing.
-- These natives affect only the local client and are released after every
-- request, so normal play is not permanently altered.
local function applyVisualBaseline()
    TriggerEvent('nyc_atmosphere:pause', 'city_qa_remote')
    NetworkOverrideClockTime(12, 0, 0)
    SetWeatherTypePersist('CLEAR')
    SetWeatherTypeNowPersist('CLEAR')
    SetWeatherTypeNow('CLEAR')
    SetOverrideWeather('CLEAR')
end

local function clearVisualBaseline()
    ClearOverrideWeather()
    ClearWeatherTypePersist()
    NetworkClearClockTimeOverride()
    TriggerEvent('nyc_atmosphere:resume', 'city_qa_remote')
end

CreateThread(function()
    while true do
        if hideHudActive then
            Wait(0)
            HideHudAndRadarThisFrame()
        else
            Wait(250)
        end
    end
end)

RegisterNUICallback('captureDone', function(data, cb)
    cb({ ok = true })
    local id = data and data.id
    if id and pendingCapture[id] ~= nil then
        pendingCapture[id] = data
    end
end)

local function sendChunked(reqId, shotName, b64, telemetry)
    -- Net events are reliable but deliberately have a small payload ceiling.
    -- Keeping this comfortably below the ceiling also leaves room for the
    -- request metadata and prevents a high-detail JPEG from disconnecting the
    -- client with "Reliable network event size overflow".
    local chunkSize = 6000
    local total = b64 and #b64 or 0
    local parts = math.max(1, math.ceil(total / chunkSize))
    for idx = 1, parts do
        local slice = total > 0 and b64:sub((idx - 1) * chunkSize + 1, idx * chunkSize) or ''
        TriggerServerEvent('city_qa_remote:chunk', reqId, shotName or '', idx, parts, slice, idx == parts and telemetry or nil)
        -- Pace the upload so a large capture cannot flood the reliable-event
        -- queue on a normal local FXServer connection.
        Wait(40)
    end
end

RegisterNetEvent('city_qa_remote:run', function(req)
    CreateThread(function()
        local reqId = tostring(req.id or GetGameTimer())
        local cmds = req.commands or {}
        if req.hide_hud ~= nil then
            hideHudActive = req.hide_hud == true
        end
        if req.visual_baseline == true then
            applyVisualBaseline()
            Wait(300)
        end

        for _, cmd in ipairs(cmds) do
            ExecuteCommand(cmd)
            Wait(req.step_wait_ms or 150)
        end

        if req.stream_xyz and #req.stream_xyz >= 3 then
            local sx, sy, sz = tonumber(req.stream_xyz[1]), tonumber(req.stream_xyz[2]), tonumber(req.stream_xyz[3])
            RequestCollisionAtCoord(sx, sy, sz)
            NewLoadSceneStartSphere(sx, sy, sz, req.stream_radius or 220.0, 0)
            local deadline = GetGameTimer() + (req.stream_timeout_ms or 3500)
            while GetGameTimer() < deadline do
                RequestCollisionAtCoord(sx, sy, sz)
                if IsNewLoadSceneLoaded() then break end
                Wait(50)
            end
            NewLoadSceneStop()
            -- Re-pin streaming focus to scripted cam if active (NewLoadSceneStop clears focus)
            local activeCam = GetRenderingCam()
            if activeCam ~= -1 then
                local cc = GetCamCoord(activeCam)
                SetFocusPosAndVel(cc.x, cc.y, cc.z, 0.0, 0.0, 0.0)
            end
        end

        Wait(req.settle_ms or 900)

        local ped = PlayerPedId()
        local pos = GetEntityCoords(ped)
        local camPos = GetFinalRenderedCamCoord()
        local camRot = GetFinalRenderedCamRot(2)
        local foundG, groundZ = GetGroundZFor_3dCoord(camPos.x, camPos.y, camPos.z + 100.0, false)
        local foundPedG, pedGroundZ = GetGroundZFor_3dCoord(pos.x, pos.y, pos.z + 100.0, false)
        local interiorId = GetInteriorFromEntity(ped)
        local camInteriorId = GetInteriorAtCoords(camPos.x, camPos.y, camPos.z)
        local roomHash = interiorId ~= 0 and GetRoomKeyFromEntity(ped) or 0

        local telemetry = {
            ok = true,
            ped = { x = pos.x, y = pos.y, z = pos.z, ground_found = foundPedG == 1 or foundPedG == true, ground_z = pedGroundZ },
            cam = { x = camPos.x, y = camPos.y, z = camPos.z, pitch = camRot.x, heading = camRot.z, ground_found = foundG == 1 or foundG == true, ground_z = groundZ },
            interior_ped = interiorId,
            interior_cam = camInteriorId,
            room_hash = roomHash,
            -- what the engine itself rendered: the room the viewport is in, and the placement it uses
        }
        local okVp, vpRoom = pcall(GetRoomKeyForGameViewport)
        telemetry.viewport_room = okVp and vpRoom or nil
        if camInteriorId ~= 0 then
            local okInt, err = pcall(function()
                local px, py, pz = GetInteriorPosition(camInteriorId)
                if type(px) ~= 'number' then px, py, pz = px.x, px.y, px.z end
                local qx, qy, qz, qw = GetInteriorRotation(camInteriorId)
                telemetry.interior_cam_pos = { x = px, y = py, z = pz }
                telemetry.interior_cam_rot = { x = qx, y = qy, z = qz, w = qw }
            end)
            if not okInt then telemetry.interior_err = tostring(err) end
        end
        if type(req.check_models) == 'table' then
            local models = {}
            for _, mname in ipairs(req.check_models) do
                local h = GetHashKey(mname)
                models[mname] = (IsModelInCdimage(h) == 1 or IsModelInCdimage(h) == true) and (IsModelValid(h) == 1 or IsModelValid(h) == true)
            end
            telemetry.models = models
        end
        if type(req.model_dims) == 'table' then
            -- bounding-box size (x, y, z metres) of vanilla/streamed models, for picking props by real size
            local dims = {}
            for _, mname in ipairs(req.model_dims) do
                local h = GetHashKey(mname)
                if IsModelInCdimage(h) then
                    RequestModel(h)
                    local td = GetGameTimer() + 2000
                    while not HasModelLoaded(h) and GetGameTimer() < td do Wait(25) end
                    local mn, mx = GetModelDimensions(h)
                    dims[mname] = { mx.x - mn.x, mx.y - mn.y, mx.z - mn.z, min = { mn.x, mn.y, mn.z }, max = { mx.x, mx.y, mx.z } }
                    SetModelAsNoLongerNeeded(h)
                else
                    dims[mname] = false
                end
            end
            telemetry.model_dims = dims
        end
        if type(req.texture_res) == 'table' then
            -- {txd, texture} pairs: resolution the client resolves (4x4 = missing in the loaded dictionary)
            local tres = {}
            for _, pair in ipairs(req.texture_res) do
                local txd, tex = pair[1], pair[2]
                RequestStreamedTextureDict(txd, false)
                local td = GetGameTimer() + 2000
                while not HasStreamedTextureDictLoaded(txd) and GetGameTimer() < td do Wait(25) end
                local r = GetTextureResolution(txd, tex)
                tres[txd .. '/' .. tex] = { r.x, r.y }
            end
            telemetry.texture_res = tres
        end
        if type(req.find_models) == 'table' then
            -- {x, y, z, radius, model}: nearest world object of that model (map ymap props included) -> distance or false
            local found = {}
            for i, q in ipairs(req.find_models) do
                local x, y, z, r, m = tonumber(q[1]), tonumber(q[2]), tonumber(q[3]), tonumber(q[4]) or 5.0, q[5]
                RequestCollisionAtCoord(x, y, z)
                local obj = GetClosestObjectOfType(x, y, z, r, GetHashKey(m), false, false, false)
                if obj ~= 0 then
                    local c = GetEntityCoords(obj)
                    found[i] = { model = m, dist = #(c - vector3(x, y, z)), x = c.x, y = c.y, z = c.z }
                else
                    found[i] = { model = m, dist = false }
                end
            end
            telemetry.find_models = found
        end
        if req.atmosphere then
            -- nyc_atmosphere (/nycaura) state as the client sees it right now
            local okSt, st = pcall(function() return exports.nyc_atmosphere:status() end)
            local okN, curName = pcall(GetTimecycleModifierNameByIndex, GetTimecycleModifierIndex())
            telemetry.atmosphere = {
                status = okSt and st or tostring(st),
                active_index = GetTimecycleModifierIndex(),
                active_name = okN and curName or nil,
                weather_prev = GetPrevWeatherTypeHashName(),
                weather_next = GetNextWeatherTypeHashName(),
                overcast_hash = GetHashKey('OVERCAST'),
                clock = { GetClockHours(), GetClockMinutes() },
            }
        end
        if type(req.check_resources) == 'table' then
            local resources = {}
            for _, rname in ipairs(req.check_resources) do
                resources[rname] = GetResourceState(rname)
            end
            telemetry.resources = resources
        end
        if type(req.check_txds) == 'table' then
            local txds = {}
            for _, tname in ipairs(req.check_txds) do
                RequestStreamedTextureDict(tname, false)
                local td = GetGameTimer() + 1500
                while not HasStreamedTextureDictLoaded(tname) and GetGameTimer() < td do Wait(25) end
                txds[tname] = HasStreamedTextureDictLoaded(tname) == 1 or HasStreamedTextureDictLoaded(tname) == true
            end
            telemetry.txds = txds
        end

        if req.screenshot then
            pendingCapture[reqId] = false
            SendNUIMessage({
                type = 'capture',
                id = reqId,
                width = req.width or 1280,
                height = req.height or 720,
                quality = req.quality or 0.82,
            })
            local deadline = GetGameTimer() + 5000
            while pendingCapture[reqId] == false and GetGameTimer() < deadline do
                Wait(50)
            end
            local cap = pendingCapture[reqId]
            pendingCapture[reqId] = nil
            if type(cap) == 'table' and cap.ok and type(cap.dataUrl) == 'string' then
                local comma = cap.dataUrl:find(',', 1, true)
                local b64 = comma and cap.dataUrl:sub(comma + 1) or cap.dataUrl
                telemetry.screenshot_ok = true
                telemetry.b64_len = #b64
                if req.restore_hud ~= false then hideHudActive = false end
                if req.visual_baseline == true then clearVisualBaseline() end
                sendChunked(reqId, req.screenshot, b64, telemetry)
                return
            else
                telemetry.screenshot_ok = false
                telemetry.screenshot_error = type(cap) == 'table' and cap.error or 'timeout'
            end
        end

        if req.restore_hud ~= false then hideHudActive = false end
        if req.visual_baseline == true then clearVisualBaseline() end
        sendChunked(reqId, '', '', telemetry)
    end)
end)
