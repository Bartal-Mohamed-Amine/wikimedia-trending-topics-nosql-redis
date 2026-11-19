@echo off
:: ============================================================
:: Trending-Topics Engine — Script de lancement rapide
:: Double-cliquez sur ce fichier OU lancez-le depuis PowerShell
:: ============================================================

cd /d "c:\Users\medam\OneDrive - Université Internationale de Rabat\nosql project"

echo.
echo  =========================================
echo   TRENDING-TOPICS ENGINE — Redis NoSQL
echo  =========================================
echo.
echo  [1] Demarrer Redis (Docker)
echo  [2] Ingerer les donnees dans Redis
echo  [3] Top-10 derniere heure (EN)
echo  [4] Top-10 24h glissantes (EN)
echo  [5] Detecter les pics viraux
echo  [6] Parts de marche par langue
echo  [7] Lancer l'API REST (http://localhost:8000/docs)
echo  [8] Lancer les benchmarks
echo  [9] Lancer les tests
echo  [0] Quitter
echo.
set /p choix="Votre choix : "

if "%choix%"=="1" (
    docker compose -f docker/docker-compose.yml up -d
    echo Redis demarre. Interface : http://localhost:8081
    pause
    goto :eof
)
if "%choix%"=="2" (
    python -m src.cli --ingest
    pause
    goto :eof
)
if "%choix%"=="3" (
    python -m src.cli --top 10 --lang en
    pause
    goto :eof
)
if "%choix%"=="4" (
    python -m src.cli --top24h 10 --lang en
    pause
    goto :eof
)
if "%choix%"=="5" (
    python -m src.cli --spikes --lang en
    pause
    goto :eof
)
if "%choix%"=="6" (
    python -m src.cli --market-share
    pause
    goto :eof
)
if "%choix%"=="7" (
    start "" http://localhost:8000/docs
    python -m uvicorn src.api:app --reload
    pause
    goto :eof
)
if "%choix%"=="8" (
    python -m src.benchmark.bench_ingestion
    python -m src.benchmark.bench_variants
    python -m src.probabilistic.benchmark_probabilistic
    pause
    goto :eof
)
if "%choix%"=="9" (
    python -m pytest tests/ -v
    pause
    goto :eof
)
if "%choix%"=="0" goto :eof

echo Choix invalide.
pause
