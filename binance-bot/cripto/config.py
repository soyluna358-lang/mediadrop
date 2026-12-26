"""Límites y ajustes. Los límites fijos solo se pueden endurecer, nunca relajar."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal as D
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

# Límites fijos pedidos por el usuario.
MAX_POSICIONES = 3
MAX_FRACCION_MONEDA = D("0.50")
MAX_PERDIDA_TOTAL = D("0.25")

COMISION = D("0.001")  # 0,10 % por operación; se usa para simular y estimar


@dataclass(frozen=True)
class Ajustes:
    # 1. Escáner
    volumen_minimo: D = D("30000000")  # USDT en 24 h
    max_candidatos: int = 20
    # 2. Volumen
    max_cuota_hora: D = D("0.35")
    operaciones_minimas: int = 50000
    min_cuota_compradora: D = D("0.51")
    # 3. Riesgos
    dias_minimos_cotizando: int = 180
    max_cambio_24h: D = D("12")  # en %, hacia arriba o hacia abajo
    spread_maximo: D = D("0.0015")
    profundidad_minima: D = D("20000")
    # 4. Asignación
    fraccion_por_operacion: D = D("0.40")
    max_cuota_paso: D = D("0.03")  # lo que se puede perder por redondeo de cantidad
    # 6 y 7. Salidas, respecto al coste con comisiones
    stop_loss: D = D("0.05")
    toma_beneficios: D = D("0.08")
    horas_sin_repetir: int = 24
    # Ritmo, en segundos
    pausa_vigilancia: int = 30
    pausa_escaneo: int = 900

    def __post_init__(self) -> None:
        if not 0 < self.fraccion_por_operacion <= MAX_FRACCION_MONEDA:
            raise ValueError("fraccion_por_operacion debe estar entre 0 y 0.50")
        if not 0 < self.stop_loss < 1 or self.toma_beneficios <= 0:
            raise ValueError("stop_loss o toma_beneficios no válidos")


def limite_perdida(capital: D, tolerancia: D) -> D:
    """Lo que ocurra antes: la cantidad que dijo el usuario o el 25 % del capital."""
    if capital <= 0 or tolerancia <= 0:
        raise ValueError("El capital y la pérdida máxima deben ser mayores que 0")
    return min(tolerancia, capital * MAX_PERDIDA_TOTAL)


def cargar_env(ruta: Path = RAIZ / ".env") -> None:
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8-sig").splitlines():
        nombre, sep, valor = linea.strip().partition("=")
        if sep and not nombre.startswith("#"):
            os.environ.setdefault(nombre.strip(), valor.strip().strip("\"'"))
