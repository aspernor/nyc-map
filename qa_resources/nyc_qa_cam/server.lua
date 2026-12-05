RegisterNetEvent('nyc_qa_cam:trigger', function(payload)
    SaveResourceFile(GetCurrentResourceName(), 'capture_trigger.json', json.encode(payload), -1)
end)
