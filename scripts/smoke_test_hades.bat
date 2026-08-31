@echo off
setlocal enabledelayedexpansion

REM Smoke test for HADES exports on Windows.
REM Usage:
REM   smoke_test_hades.bat C:\path\to\USER_EXPORT [C:\path\to\BACKUP_EXPORT]

if "%~1"=="" (
  echo Usage: %~nx0 USER_EXPORT [BACKUP_EXPORT]
  exit /b 2
)

set USER_EXPORT=%~1
set BACKUP_EXPORT=%~2
set OUT=%CD%\smoke

echo [1/7] scan
python -m psi_export_rebuilder.cli scan --user-export "%USER_EXPORT%" --out "%OUT%\scan" --remove-empty
if errorlevel 1 exit /b %errorlevel%

echo [2/7] index
python -m psi_export_rebuilder.cli index --user-export "%USER_EXPORT%" --out "%OUT%\index"
if errorlevel 1 exit /b %errorlevel%

echo [3/7] transform (xlsx->csv)
python -m psi_export_rebuilder.cli transform --user-export "%USER_EXPORT%" --out "%OUT%\transform" --xlsx-csv
if errorlevel 1 exit /b %errorlevel%

echo [4/7] qc
python -m psi_export_rebuilder.cli qc --user-export "%USER_EXPORT%" --out "%OUT%\qc" --round-check --csv-root "%OUT%\transform\tables\csv"
if errorlevel 1 exit /b %errorlevel%

echo [5/7] link
python -m psi_export_rebuilder.cli link --user-export "%USER_EXPORT%" --out "%OUT%\link"
if errorlevel 1 exit /b %errorlevel%

if not "%BACKUP_EXPORT%"=="" (
  echo [6/7] map
  python -m psi_export_rebuilder.cli map --user-export "%USER_EXPORT%" --backup-export "%BACKUP_EXPORT%" --out "%OUT%\map" --algo sha256
  if errorlevel 1 exit /b %errorlevel%

  echo [6b/7] qc mapping
  python -m psi_export_rebuilder.cli qc --user-export "%USER_EXPORT%" --out "%OUT%\qc_map" --mapping-dir "%OUT%\map"
  if errorlevel 1 exit /b %errorlevel%
)

echo [7/7] dedup
python -m psi_export_rebuilder.cli dedup --source-root "%USER_EXPORT%" --out "%OUT%\dedup" --keep-k 2
if errorlevel 1 exit /b %errorlevel%

echo DONE. Outputs in: %OUT%
exit /b 0
