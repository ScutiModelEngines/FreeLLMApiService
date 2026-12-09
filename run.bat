@echo off
rem FreeLLMApiService menu. The service runs from docker-compose.yml on the ZimaOS server; this folder is copied there.
cd /d "%~dp0"
set HOST=lex@scutiserver1.local
set DEST=/media/ZimaOS-HD/Apps/ModelEngines
if /i "%~1"=="deploy" goto deploy
if /i "%~1"=="pull" goto pull
if /i "%~1"=="push" goto push

:menu
echo.
echo FreeLLMApiService
echo.
echo   1  Deploy ^(copy this folder to the server, starts nothing^)
echo   2  Pull model stats to _models.csv
echo   3  Push edited _models.csv to the server
echo   Q  Quit
echo.
choice /c 123Q /n /m "What do you want to do? "
if errorlevel 4 exit /b 0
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

:push
uv run --no-project tools\model_stats.py push
pause
exit /b %errorlevel%

:fail
echo Copy failed.
pause
exit /b 1
