@echo off
setlocal enabledelayedexpansion

REM ------------------------------------------------------------
REM PSI Export Rebuilder - Windows smoke test (regen backup)
REM
REM What it does:
REM 1) scan user export
REM 2) map user export <-> original internal backup (hash equivalence)
REM 3) transform: tif chunk + xlsx->csv
REM 4) qc
REM 5) dedup
REM 6) regenerate a new internal backup (convertReport.xml + BackupedFiles)
REM
REM REQUIREMENTS:
REM - psi-rebuild must be available in PATH (installed package)
REM - ORIGINAL_BACKUP must contain convertReport.xml
REM
REM ------------------------------------------------------------

REM === EDIT THESE ===
set "USER_EXPORT=C:\path\to\USER_EXPORT"
set "ORIGINAL_BACKUP=F:\ExpID_90_Date_2026-04-03_Time_06-10-00"

REM Output root (will be created). Use a dedicated folder to keep original backup isolated.
set "OUT_ROOT=out_smoke"

if not exist "%USER_EXPORT%" (
  echo [ERROR] USER_EXPORT does not exist: %USER_EXPORT%
  exit /b 1
)
if not exist "%ORIGINAL_BACKUP%" (
  echo [ERROR] ORIGINAL_BACKUP does not exist: %ORIGINAL_BACKUP%
  exit /b 1
)
if not exist "%ORIGINAL_BACKUP%\convertReport.xml" (
  echo [ERROR] convertReport.xml missing in ORIGINAL_BACKUP: %ORIGINAL_BACKUP%
  exit /b 1
)

REM Clean output
if exist "%OUT_ROOT%" rmdir /s /q "%OUT_ROOT%"
mkdir "%OUT_ROOT%"

echo [1/6] scan
psi-rebuild scan --user-export "%USER_EXPORT%" --out "%OUT_ROOT%\scan" --remove-empty
if errorlevel 1 exit /b 1

echo [2/6] map
psi-rebuild map --user-export "%USER_EXPORT%" --backup-export "%ORIGINAL_BACKUP%" --out "%OUT_ROOT%\map"
if errorlevel 1 exit /b 1

echo [3/6] transform (tif chunk + xlsx->csv)
psi-rebuild transform --user-export "%USER_EXPORT%" --out "%OUT_ROOT%\transform" --tif-chunk --xlsx-csv
if errorlevel 1 exit /b 1

echo [4/6] qc
psi-rebuild qc --user-export "%USER_EXPORT%" --out "%OUT_ROOT%\qc" --round-check --mapping-dir "%OUT_ROOT%\map" --tif-chunk-index "%OUT_ROOT%\transform\tif_chunk_store\index.jsonl" --csv-root "%OUT_ROOT%\transform\tables\csv"
if errorlevel 1 exit /b 1

echo [5/6] dedup
psi-rebuild dedup --source-root "%USER_EXPORT%" --out "%OUT_ROOT%\dedup" --keep-k 2
if errorlevel 1 exit /b 1

echo [6/6] regen-backup
psi-rebuild regen-backup --original-backup "%ORIGINAL_BACKUP%" --dedup-root "%OUT_ROOT%\dedup" --mapping-json "%OUT_ROOT%\map\mapping.json" --out-backup "%OUT_ROOT%\regen_backup"
if errorlevel 1 exit /b 1

echo.
echo [OK] Smoke test complete.
echo Regen report: %OUT_ROOT%\regen_backup\regen_report.json
echo Convert report QC: %OUT_ROOT%\regen_backup\qc_convert_report_consistency.json
endlocal
