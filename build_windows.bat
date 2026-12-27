@echo off
rem Windows exe build (PyInstaller)
pip install pyinstaller
pyinstaller --onefile --windowed --name EcuDefGenerator app.py
echo.
echo dist\EcuDefGenerator.exe ができました。
echo reference フォルダを exe と同じ場所に置いて使ってください。
pause
