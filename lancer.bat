@echo off
:: ============================================================
:: Trending-Topics Engine - lancement rapide (Windows)
:: Se place automatiquement dans le dossier du projet.
:: Toutes les donnees viennent des dumps reels Wikimedia :
::   https://dumps.wikimedia.org/other/pageviews/
:: ============================================================

cd /d "%~dp0"

echo.
echo  =========================================
echo   TRENDING-TOPICS ENGINE - Redis NoSQL
echo  =========================================
echo.
echo  [1] Demarrer Redis (Docker)
echo  [2] Telecharger des dumps Wikimedia reels
echo  [3] Ingerer les dumps dans Redis
echo  [4] Top-10 derniere heure
echo  [5] Top-10 24h glissantes
echo  [6] Detecter les pics
echo  [7] Parts de trafic par langue
echo  [8] Lancer l'API REST (http://localhost:8000/docs)
echo  [9] Lancer les benchmarks (dumps reels requis)
echo  [T] Lancer les tests
echo  [0] Quitter
echo.
set /p choix="Votre choix : "

if "%choix%"=="1" (
    docker compose -f docker/docker-compose.yml up -d redis redis-commander
    echo Redis demarre. Interface : http://localhost:8081
    pause
    goto :eof
)
if "%choix%"=="2" (
    set /p debut="Premiere heure UTC (AAAA-MM-JJTHH, ex. 2026-11-17T00) : "
    set /p heures="Nombre d'heures (ex. 26) : "
    python -m src.cli --download --start %debut% --hours %heures%
    pause
    goto :eof
)
if "%choix%"=="3" (
    python -m src.cli --ingest
    pause
    goto :eof
)
if "%choix%"=="4" (
    python -m src.cli --top 10 --lang en
    pause
    goto :eof
)
if "%choix%"=="5" (
    python -m src.cli --top24h 10 --lang en
    pause
    goto :eof
)
if "%choix%"=="6" (
    python -m src.cli --spikes --lang en
    pause
    goto :eof
)
if "%choix%"=="7" (
    python -m src.cli --market-share
    pause
    goto :eof
)
if "%choix%"=="8" (
    start "" http://localhost:8000/docs
    python -m uvicorn src.api:app --reload
    pause
    goto :eof
)
if "%choix%"=="9" (
    python -m src.benchmark.bench_ingestion
    python -m src.benchmark.bench_variants
    python -m src.benchmark.bench_queries
    python -m src.probabilistic.benchmark_probabilistic
    pause
    goto :eof
)
if /i "%choix%"=="T" (
    python -m pytest tests/ -v
    pause
    goto :eof
)
if "%choix%"=="0" goto :eof

echo Choix invalide.
pause
