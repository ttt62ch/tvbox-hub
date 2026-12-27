@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title TVBox 数据源工坊
set "PYEXE="
where py >nul 2>nul
if not errorlevel 1 set "PYEXE=py -3"
if not defined PYEXE (
  where python >nul 2>nul
  if not errorlevel 1 set "PYEXE=python"
)
if not defined PYEXE goto nopy
%PYEXE% -m tvboxhub %*
if errorlevel 1 goto fail
goto end
:nopy
echo.
echo 未找到 Python 3.10+，请先安装 Python 并勾选 Add to PATH。
pause
goto end
:fail
echo.
echo 启动失败，请查看 logs 目录下的日志。
pause
:end
