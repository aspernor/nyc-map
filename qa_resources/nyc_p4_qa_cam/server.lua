local SIGNAL_PATH = 'C:/Users/Joshua/nyc-map/qa_shots/phase4/_signal.txt'

local function writeSignal(val)
    local s = tostring(val)
    SaveResourceFile(GetCurrentResourceName(), 'snap_signal.txt', s, -1)
    local f = io.open(SIGNAL_PATH, 'w')
    if f then
        f:write(s)
        f:close()
    end
    print('[p4qa] Signal written -> ' .. s)
end

RegisterNetEvent('p4qa:snap')
AddEventHandler('p4qa:snap', function(filename)
    writeSignal(filename)
end)

RegisterNetEvent('p4qa:done')
AddEventHandler('p4qa:done', function()
    writeSignal('DONE')
end)

-- dev_reload diagnostics from the client (e.g. p4mlo interior swap results) -> server console / log
RegisterNetEvent('p4qa:log')
AddEventHandler('p4qa:log', function(msg)
    print(tostring(msg):sub(1, 400))
end)
