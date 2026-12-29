@echo off
chcp 65001 >nul
setlocal
set PYTHONIOENCODING=utf-8
rem 本机需要走 Clash 等代理时：先 set QBRAIN_PROXY=http://127.0.0.1:7877
if defined QBRAIN_PROXY set HTTP_PROXY=%QBRAIN_PROXY%
if defined QBRAIN_PROXY set HTTPS_PROXY=%QBRAIN_PROXY%
"%~dp0.venv\Scripts\python.exe" -m qbrain run %*
endlocal