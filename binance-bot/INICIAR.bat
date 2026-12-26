@echo off
title Bot de Binance - modo papel (dinero ficticio)
cd /d "%~dp0"
if not exist "cripto\__init__.py" (
  echo Primero extrae el ZIP: clic derecho sobre el archivo, "Extraer todo".
  pause
  exit /b 1
)
python -c "import sys; sys.exit(sys.version_info < (3, 11))"
if errorlevel 1 (
  echo No se encontro Python 3.11 o posterior.
  pause
  exit /b 1
)
rem La primera vez: 20 $ de capital y 20 $ de perdida aceptada; el limite del 25 % lo deja en 5 $.
python -c "import sys; from cripto.registro import Registro; sys.exit(not Registro('papel.db').configurado)"
if errorlevel 1 (
  (echo 20& echo 20& echo si)| python -m cripto configurar papel
  echo.
)
python -m cripto iniciar papel
pause
