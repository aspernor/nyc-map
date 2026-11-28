local raw = LoadResourceFile(GetCurrentResourceName(), 'data/spawns.json')
local presets = raw and json.decode(raw) or {}
print(('[city_spawn] Loaded %d spawn presets.'):format(#presets))
