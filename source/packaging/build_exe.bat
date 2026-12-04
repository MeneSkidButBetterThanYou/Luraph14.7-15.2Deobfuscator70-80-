@echo off
rem Builds dist\Deobfuscator\Deobfuscator.exe  (double-click this file on Windows)
rem Needs Python 3.11+ from python.org or the Microsoft Store (tick "Add to PATH").
setlocal
cd /d "%~dp0\.."
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
echo [1/3] Installing PyInstaller...
%PY% -m pip install --upgrade pyinstaller || goto :fail
echo [2/3] Building...
%PY% -m PyInstaller packaging\Deobfuscator.spec --noconfirm --clean --distpath dist --workpath build || goto :fail
echo [3/3] Smoke test...
dist\Deobfuscator\deobf-cli.exe --help >nul || goto :fail
rem a PyPy next to the exe lifts big scripts ~2x faster: copy one in if found
if exist pypy\pypy3.exe (
  xcopy /e /i /q /y pypy dist\Deobfuscator\pypy >nul
) else (
  for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\PyPy.PyPy.3*") do (
    for /d %%E in ("%%D\*") do if exist "%%E\pypy3.exe" xcopy /e /i /q /y "%%E" dist\Deobfuscator\pypy >nul
  )
)
if exist dist\Deobfuscator\pypy\pypy3.exe (echo PyPy bundled) else (echo no PyPy found: winget install PyPy.PyPy.3.11 and build again for faster big scripts)
echo.
echo Done:  %CD%\dist\Deobfuscator\Deobfuscator.exe
echo Zip the whole dist\Deobfuscator folder to share it (the exe needs the files next to it).
explorer dist\Deobfuscator
pause
exit /b 0
:fail
echo BUILD FAILED
pause
exit /b 1
