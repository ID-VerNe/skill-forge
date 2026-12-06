@echo off
rem 用法：open.cmd [overview|assembly|cutlist|diff]
setlocal
set PAGE=%~1
if "%PAGE%"=="" set PAGE=overview
start "" "%~dp0pages\%PAGE%.html"
