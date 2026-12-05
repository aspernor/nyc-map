@echo off
rem map-mcp over Streamable HTTP for remote clients (Grok etc.): http://127.0.0.1:3002/mcp
rem Then in another window:  ngrok http 3002
rem Prints the paste-ready Grok link (https://<ngrok-host>/<key>/mcp) once ngrok is up. Extra args pass through.
set TEMP=D:\nyc-map-build\tmp
set TMP=D:\nyc-map-build\tmp
set PYTHONIOENCODING=utf-8
set PYTHONDONTWRITEBYTECODE=1
cd /d C:\Users\Joshua\nyc-map
"D:\nyc-map-build\.venv\Scripts\python.exe" -B tools\mcp_pipeline\server.py --transport http --port 3002 --show-key %*
