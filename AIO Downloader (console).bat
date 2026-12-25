@echo off
cd /d "%~dp0"
python -B "app\aio_downloader.py" %*
pause
