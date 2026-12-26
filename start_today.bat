@echo off
rem Double-click to carry on: backs up to GitHub, continues the version B test and opens the review screen.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo The .venv folder is missing. Follow Setup in README.md first.
  pause
  exit /b 1
)
for /f "usebackq delims=" %%k in (`powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('GROQ_API_KEY','User')"`) do set "GROQ_API_KEY=%%k"

echo Starting the version B test in its own window...
start "Version B test" cmd /k ".venv\Scripts\python.exe -u src\agent.py --ids reports\eval_ids.txt --limit 24"

echo Opening the review screen...
start "Review screen" cmd /k ".venv\Scripts\python.exe -m streamlit run app\review.py"

echo Backing up to GitHub...
git push
echo.
echo Done. Leave the other two windows open. You can close this one.
pause
