fx_version 'cerulean'
game 'gta5'

name 'city_qa_remote'
description 'Dev-only remote camera, telemetry probe, and GPU frame capture via CfxTexture'
version '0.1.0'

ui_page 'html/index.html'

files {
    'html/index.html',
}

client_scripts {
    'client.lua',
}

server_scripts {
    'server.lua',
}
