@echo off
rem FreeLLMApiService menu. The service runs from docker-compose.yml on the ZimaOS server; this folder is copied there.
cd /d "%~dp0"
set HOST=lex@scutiserver1.local
set DEST=/media/ZimaOS-HD/Apps/ModelEngines
if /i "%~1"=="deploy" goto deploy
if /i "%~1"=="pull" goto pull
if /i "%~1"=="push" goto push
if /i "%~1"=="test" goto test
if /i "%~1"=="apply" goto apply

:menu
echo.
echo FreeLLMApiService
echo.
echo   1  Deploy ^(copy this folder to the server, starts nothing^)
echo   2  Pull model stats to _models.csv
echo   3  Push edited _models.csv to the server
echo   4  Test every model and mark the free ones
echo   5  Disable paid or broken models, enable working ones
echo   Q  Quit
echo.
choice /c 12345Q /n /m "What do you want to do? "
if errorlevel 6 exit /b 0
if errorlevel 5 goto apply
if errorlevel 4 goto test
if errorlevel 3 goto push
if errorlevel 2 goto pull

:deploy
cd /d "%~dp0.."
echo Copying FreeLLMApiService to %HOST%:%DEST% ...
ssh %HOST% "mkdir -p %DEST%" || goto fail
scp -r FreeLLMApiService %HOST%:%DEST%/ || goto fail

echo Done.
pause
exit /b 0

:pull
uv run --no-project tools\model_stats.py pull
pause
exit /b %errorlevel%

:test
uv run --no-project tools\health.py test
pause
exit /b %errorlevel%

:apply
uv run --no-project tools\health.py apply
pause
exit /b %errorlevel%

:push
uv run --no-project tools\model_stats.py push
pause
exit /b %errorlevel%

:fail
echo Copy failed.
pause
exit /b 1
