@echo off
cd /d "%~dp0.."
taskkill /f /im MemWise.exe >nul 2>&1
rem 2026-12-10：版本/图标变更加 --clean；统一 python -B -m PyInstaller（防 pyc 锁与旧缓存复用）
python -B -m PyInstaller MemWise.spec --distpath dist --workpath build --noconfirm --clean
echo 打包完成！exe 位于 dist 目录
pause
