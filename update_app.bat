@echo off
d:
cd "D:\Aplikasi SWD\it-asset-app"

echo === 1. MEMATIKAN APLIKASI YANG SEDANG JALAN ===
taskkill /F /IM python.exe /T

echo === 2. MENARIK KODE TERBARU DARI GITHUB ===
git pull origin main

echo === 3. MENJALANKAN KEMBALI APLIKASI DI BACKGROUND ===
wscript "D:\Aplikasi SWD\it-asset-app\run_invisible.vbs"

echo === SELESAI! APLIKASI SUDAH TER-UPDATE ===