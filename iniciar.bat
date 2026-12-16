@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title Fluens - Sistema de Avaliacao Ambiental

cd /d "%~dp0"

echo ============================================================
echo   Fluens - Sistema de Avaliacao Ambiental
echo ============================================================
echo.

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "SYS_PY="

if exist "%VENV_PY%" goto :check_deps

:: Procura o executavel do Python instalado no PC
for %%P in (
    "%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
) do (
    if not defined SYS_PY if exist %%~P set "SYS_PY=%%~P"
)

if not defined SYS_PY (
    python --version >nul 2>&1
    if not errorlevel 1 set "SYS_PY=python"
)

if not defined SYS_PY (
    echo [ERRO] Python 3.10+ nao encontrado no computador.
    echo Instale o Python em https://www.python.org/downloads/ e tente novamente.
    echo.
    pause
    exit /b 1
)

echo [1/3] Criando ambiente virtual (.venv)...
"%SYS_PY%" -m venv "%~dp0.venv"
if errorlevel 1 (
    echo [ERRO] Falha ao criar o ambiente virtual .venv.
    pause
    exit /b 1
)

:check_deps
"%VENV_PY%" -c "import flask, flask_login, flask_sqlalchemy, pandas, openpyxl, pypdf, xhtml2pdf, dotenv" >nul 2>&1
if errorlevel 1 (
    echo [2/3] Instalando dependencias de requirements.txt...
    "%VENV_PY%" -m pip install --no-warn-script-location -r "%~dp0requirements.txt"
    if errorlevel 1 (
        echo [ERRO] Falha ao instalar as dependencias do projeto.
        pause
        exit /b 1
    )
)

if not exist "%~dp0instance\monitoramento.db" (
    echo [3/3] Inicializando banco de referencia legal...
    "%VENV_PY%" "%~dp0init_db.py"
    if errorlevel 1 (
        echo [ERRO] Falha ao inicializar o banco de dados.
        pause
        exit /b 1
    )
)

echo.
echo Servidor pronto em: http://127.0.0.1:5000
echo Pressione CTRL+C nesta janela para encerrar o servidor.
echo.

start "" /b cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:5000"
"%VENV_PY%" "%~dp0run.py"

if errorlevel 1 (
    echo.
    echo [ERRO] O servidor foi encerrado com erro.
    pause
    exit /b 1
)
endlocal
