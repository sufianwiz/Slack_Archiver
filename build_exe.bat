@echo off
rem Builds "Slack Archiver.exe" in this folder. Needs Python 3.11 or newer and internet.
setlocal
cd /d "%~dp0"
set "WORK=%TEMP%\slack-archiver-build-%RANDOM%"
py -3 -m venv "%WORK%\env" || goto failed
"%WORK%\env\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt pyinstaller || goto failed
"%WORK%\env\Scripts\python.exe" -m PyInstaller --noconfirm --clean --log-level WARN --onefile --windowed ^
  --name "Slack Archiver" --icon "%CD%\icon.ico" --distpath "%CD%" --workpath "%WORK%\build" --specpath "%WORK%" ^
  --add-data "%CD%\viewer_template;viewer_template" --add-data "%CD%\README.md;." --add-data "%CD%\icon.ico;." slack_archiver_gui.py || goto failed
rmdir /s /q "%WORK%"
echo Built "%CD%\Slack Archiver.exe"
exit /b 0

:failed
echo The build failed.
exit /b 1
