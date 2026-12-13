@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "target=%~f1"
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if exist "runtime\python.exe" (
    set "runner=runtime\python.exe"
    goto ready
)
py -3 -c "import sys;sys.exit(sys.version_info[:2] < (3,9))" >nul 2>&1
if not errorlevel 1 (
    set "runner=py -3"
    goto ready
)
python -c "import sys;sys.exit(sys.version_info[:2] < (3,9))" >nul 2>&1
if not errorlevel 1 (
    set "runner=python"
    goto ready
)
echo Нужен Python 3.9+ или архив с папкой runtime. https://www.python.org/downloads/windows/
set "rc=1"
goto done
:ready
if not defined target goto menu
%runner% -I -X utf8 -B acevo_ru.py menu --game "%target%"
goto result
:menu
%runner% -I -X utf8 -B acevo_ru.py menu
:result
set "rc=%errorlevel%"
:done
popd
pause
exit /b %rc%
