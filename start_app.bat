@echo off
d:
cd "D:\Aplikasi SWD\it-asset-app"
python -m waitress --host=0.0.0.0 --port=5000 app:app