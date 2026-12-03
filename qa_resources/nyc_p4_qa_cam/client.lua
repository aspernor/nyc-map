-- Phase 4 QA: Studio ingestion + modular facade kits on bx_rpt. Coordinates come from
-- qa_shots/phase4/compute_p4qa_shots.py (each sight line checked clear of every footprint).
local SHOTS = {
    { file = "01_walkin_entrance.jpg", label = "1/4 Walk-In MLO Entrance (plaza storefront podium)", cx = 1201.36, cy = 2753.87, cz = 7.75, lx = 1207.51, ly = 2747.00, lz = 7.90, fov = 55.0 },
    { file = "02_garage_deck.jpg", label = "2/4 Richman Plaza Parking Deck (open spandrels + roof deck)", cx = 1181.10, cy = 2737.63, cz = 28.72, lx = 1189.52, ly = 2700.44, lz = 20.22, fov = 60.0 },
    { file = "03_residential_gables.jpg", label = "3/4 Undercliff Avenue Row: Studio Facade Colours + Shingle Gables", cx = 1458.36, cy = 2781.94, cz = 10.50, lx = 1458.70, ly = 2758.00, lz = 11.50, fov = 58.0 },
    { file = "04_rpt_tower_facade.jpg", label = "4/4 River Park Towers Facade (recessed windows, front vs side)", cx = 1217.51, cy = 2788.67, cz = 11.00, lx = 1200.31, ly = 2787.36, lz = 20.00, fov = 62.0 },
}

local qaCam, running, activeLabel, savedPos, currentIdx = nil, false, nil, nil, 0

local function drawHudText(text, x, y, scale)
    SetTextFont(4)
    SetTextScale(scale, scale)
    SetTextColour(255, 255, 255, 240)
    SetTextOutline()
    BeginTextCommandDisplayText('STRING')
    AddTextComponentSubstringPlayerName(text)
    EndTextCommandDisplayText(x, y)
end

CreateThread(function()
    local smoothFps = 60.0
    while true do
        if activeLabel then
            local ft = GetFrameTime()
            if ft > 0.0005 then smoothFps = smoothFps * 0.9 + (1.0 / ft) * 0.1 end
            drawHudText(('%s  |  FPS: %d'):format(activeLabel, math.floor(smoothFps + 0.5)), 0.015, 0.02, 0.48)
            Wait(0)
        else
            Wait(250)
        end
    end
end)

local function cleanupCam()
    local ped = PlayerPedId()
    running, activeLabel = false, nil
    ClearFocus()
    if qaCam then
        RenderScriptCams(false, false, 0, true, false)
        DestroyCam(qaCam, false)
        qaCam = nil
    end
    DisplayRadar(true)
    FreezeEntityPosition(ped, false)
    SetEntityVisible(ped, true, false)
    if savedPos then
        SetEntityCoordsNoOffset(ped, savedPos.x, savedPos.y, savedPos.z, false, false, false)
        savedPos = nil
    end
end

local function gotoShot(idx)
    local s = SHOTS[idx]
    if not s then return end
    local ped = PlayerPedId()
    if not savedPos then savedPos = GetEntityCoords(ped) end
    DisplayRadar(false)
    FreezeEntityPosition(ped, true)
    SetEntityVisible(ped, false, false)
    SetEntityCoordsNoOffset(ped, s.cx, s.cy, s.cz + 2.0, false, false, false)
    SetFocusPosAndVel(s.cx, s.cy, s.cz, 0.0, 0.0, 0.0)
    RequestCollisionAtCoord(s.cx, s.cy, s.cz)
    if not qaCam then
        qaCam = CreateCam('DEFAULT_SCRIPTED_CAMERA', true)
        RenderScriptCams(true, false, 0, true, false)
    end
    SetCamCoord(qaCam, s.cx, s.cy, s.cz)
    PointCamAtCoord(qaCam, s.lx, s.ly, s.lz)
    SetCamFov(qaCam, s.fov)
    activeLabel, currentIdx = s.label, idx
end

RegisterCommand('p4qa', function()
    if running then return end
    running = true
    CreateThread(function()
        for i = 1, #SHOTS do
            if not running then break end
            gotoShot(i)
            Wait(3200)
            if not running then break end
            TriggerServerEvent('p4qa:snap', SHOTS[i].file)
            Wait(1300)
        end
        TriggerServerEvent('p4qa:done')
        cleanupCam()
    end)
end, false)

RegisterCommand('p4next', function() running = false; gotoShot((currentIdx % #SHOTS) + 1) end, false)
RegisterCommand('p4exit', function() cleanupCam() end, false)
AddEventHandler('onResourceStop', function(res) if res == GetCurrentResourceName() then cleanupCam() end end)
