@echo off
rem Builds cw_compile.exe next to the local CodeWalker.Core.dll (.NET Framework 4.x csc, C# 5).
set CW=D:\nyc-map-build\tools\CodeWalker\CodeWalker
set FW=C:\Windows\Microsoft.NET\Framework64\v4.0.30319
"%FW%\csc.exe" /nologo /target:exe /platform:x64 /optimize+ /out:"%CW%\cw_compile.exe" /r:"%CW%\CodeWalker.Core.dll" /r:"%CW%\SharpDX.dll" /r:"%CW%\SharpDX.Mathematics.dll" /r:"%FW%\netstandard.dll" /r:System.Web.Extensions.dll /r:System.Core.dll /r:System.Xml.dll "%~dp0cw_compile.cs"
if errorlevel 1 exit /b 1
copy /y "%CW%\CodeWalker.exe.config" "%CW%\cw_compile.exe.config" >nul
echo built %CW%\cw_compile.exe
