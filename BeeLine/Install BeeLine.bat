@echo off
title BeeLine - installer
cd /d "%~dp0"
echo ================================================
echo   BeeLine - one-time setup
echo ================================================
echo.
echo %~dp0 | find /i "\Temp\" >nul
if not errorlevel 1 (
  echo It looks like you opened this from inside the .zip file.
  echo Please right-click the .zip, choose "Extract All", and run
  echo "Install BeeLine.bat" from the extracted folder.
  pause
  exit /b 1
)
where py >nul 2>nul
if errorlevel 1 (
  echo Step 1 of 2: installing Python. This can take a few minutes...
  echo.
  winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements
  if errorlevel 1 (
    echo.
    echo The automatic Python install didn't work.
    echo Please install Python from https://www.python.org/downloads/
    echo then double-click "Install BeeLine.bat" again.
    pause
    exit /b 1
  )
  echo.
  echo Python is installed!
  echo Please CLOSE this window and double-click "Install BeeLine.bat" ONE MORE TIME.
  pause
  exit /b 0
)
echo Step 2 of 2: installing the parts BeeLine needs...
echo.
py -3 -m pip install --upgrade --disable-pip-version-check opencv-python numpy mss truststore certifi
if errorlevel 1 (
  echo.
  echo Something went wrong. Take a screenshot of this window and send it over.
  pause
  exit /b 1
)
py -3 -c "import tkinter, cv2, mss, numpy" 2>nul
if errorlevel 1 (
  echo.
  echo Python is missing a part ^(tkinter^). Reinstall Python from python.org
  echo and keep "tcl/tk and IDLE" ticked, then run this again.
  pause
  exit /b 1
)
for /f "delims=" %%P in ('py -3 -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))"') do set PYW=%%P
set "BL_PYW=%PYW%"
set "BL_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\BeeLine.lnk'); $s.TargetPath=$env:BL_PYW; $s.Arguments=[char]34+$env:BL_DIR+'BeeLine.pyw'+[char]34; $s.WorkingDirectory=$env:BL_DIR; $s.Save()"
echo.
echo ================================================
echo   All done! A "BeeLine" shortcut is on your desktop.
echo   Opening BeeLine now...
echo ================================================
start "" "%PYW%" "%~dp0BeeLine.pyw"
timeout /t 5 >nul
