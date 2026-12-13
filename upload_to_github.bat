@echo off
title Upload VCP Edge to GitHub
echo ========================================================
echo   VCP Edge - GitHub Upload Helper
echo ========================================================
echo.

where git >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Git is not installed. Download it from https://git-scm.com/downloads
    pause
    exit /b 1
)

if not exist .git (
    echo Initializing new Git repository on branch 'main'...
    git init -b main
)

echo.
echo Staging project files (data/, venv/, and .db files are safely ignored)...
git add .

echo.
git status -s
echo.
set /p CONFIRM="Proceed with commit and push? (y/n): "
if /i not "%CONFIRM%"=="y" (
    echo Cancelled.
    pause
    exit /b 0
)

git commit -m "Initial commit: VCP Edge local stock scanner, backtester and forward tester"

where gh >nul 2>nul
if not errorlevel 1 (
    echo.
    set /p USE_GH="GitHub CLI (gh) detected! Auto-create repo and push now? (y/n): "
    if /i "%USE_GH%"=="y" (
        set /p VIS="Visibility (public or private) [private]: "
        if "%VIS%"=="" set VIS=private
        gh repo create vcp-edge-dashboard --%VIS% --source=. --remote=origin --push
        echo.
        echo Done!
        pause
        exit /b 0
    )
)

echo.
echo Create an EMPTY repository on https://github.com/new (do NOT check README/.gitignore).
echo Then paste the HTTPS repo URL below (example: https://github.com/yourname/vcp-edge-dashboard.git)
set /p REPO_URL="GitHub Repo URL: "
if "%REPO_URL%"=="" (
    echo No URL provided. Exiting.
    pause
    exit /b 1
)

git remote remove origin 2>nul
git remote add origin %REPO_URL%
git branch -M main
git push -u origin main

echo.
echo ========================================================
echo   Upload complete! Check your repository on GitHub.
echo ========================================================
pause
