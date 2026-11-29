-- Dev-only server bridge for remote QA commands & JPEG output to D:\nyc-map-build\qa\
local SELF = GetCurrentResourceName()
local REQ_FILE = 'qa_cmd.json'
local RES_FILE = 'qa_res.json'
local QA_OUT_DIR = 'D:/nyc-map-build/qa/'

local lastRaw = LoadResourceFile(SELF, REQ_FILE)
local buffers = {}

local B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
local DEC = {}
for i = 1, #B64 do
    DEC[B64:byte(i)] = i - 1
end

local function decodeBase64(data)
    local out = {}
    local n = #data
    local val, bits = 0, 0
    for i = 1, n do
        local c = DEC[data:byte(i)]
        if c ~= nil then
            val = val * 64 + c
            bits = bits + 6
            if bits >= 8 then
                bits = bits - 8
                local byte = math.floor(val / (2 ^ bits)) % 256
                out[#out + 1] = string.char(byte)
                val = val % (2 ^ bits)
            end
        end
    end
    return table.concat(out)
end

RegisterNetEvent('city_qa_remote:chunk', function(reqId, shotName, idx, total, slice, telemetry)
    local src = source
    local buf = buffers[reqId]
    if not buf then
        buf = { parts = {}, received = 0, total = total }
        buffers[reqId] = buf
    end
    if not buf.parts[idx] then
        buf.parts[idx] = slice or ''
        buf.received = buf.received + 1
    end
    if telemetry then
        buf.telemetry = telemetry
    end
    if buf.received >= buf.total then
        buffers[reqId] = nil
        local b64 = table.concat(buf.parts)
        local result = buf.telemetry or { ok = true }
        result.id = reqId
        result.player_source = src
        if shotName and shotName ~= '' and #b64 > 0 then
            local rawBytes = decodeBase64(b64)
            local safeName = shotName:gsub('[^%w_%-%.]', '_')
            local outPath = QA_OUT_DIR .. safeName
            local fh, err = io.open(outPath, 'wb')
            if fh then
                fh:write(rawBytes)
                fh:close()
                result.saved_path = outPath
                result.saved_bytes = #rawBytes
            else
                SaveResourceFile(SELF, 'shots/' .. safeName, rawBytes, #rawBytes)
                result.saved_path = 'resource:shots/' .. safeName
                result.saved_bytes = #rawBytes
                result.io_note = tostring(err)
            end
        end
        SaveResourceFile(SELF, RES_FILE, json.encode(result), -1)
        print(('[city_qa_remote] Completed %s -> %s (%d bytes)'):format(
            reqId, tostring(result.saved_path or 'telemetry-only'), tonumber(result.saved_bytes or 0)))
    end
end)

CreateThread(function()
    while true do
        Wait(500)
        local raw = LoadResourceFile(SELF, REQ_FILE)
        if raw and raw ~= '' and raw ~= lastRaw then
            lastRaw = raw
            local ok, req = pcall(json.decode, raw)
            if ok and type(req) == 'table' and req.id then
                local players = GetPlayers()
                if #players == 0 then
                    SaveResourceFile(SELF, RES_FILE, json.encode({ id = req.id, ok = false, error = 'no_connected_players' }), -1)
                else
                    TriggerClientEvent('city_qa_remote:run', tonumber(players[1]), req)
                end
            end
        end
    end
end)

print('[city_qa_remote] Ready.')
