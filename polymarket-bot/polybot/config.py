"""Límites y ajustes. Los límites fijos solo se pueden endurecer, nunca relajar."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal as D
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

# Límites fijos pedidos por el usuario.
MAX_POSICIONES = 3
MAX_FRACCION_MERCADO = D("0.50")
MAX_PERDIDA_TOTAL = D("0.25")


@dataclass(frozen=True)
class Ajustes:
    # 1. Escáner
    dias_mercado_nuevo: int = 14
    liquidez_minima: D = D("5000")
    max_candidatos: int = 40
    # 2. Volumen
    volumen_real_minimo: D = D("5000")
    billeteras_minimas: int = 25
    max_cuota_billetera: D = D("0.30")
    max_volumen_circular: D = D("0.20")
    min_presion_compradora: D = D("0.15")
    # 3. Riesgos
    horas_minimas_cierre: int = 48
    dias_maximos_cierre: int = 90
    precio_minimo: D = D("0.15")
    precio_maximo: D = D("0.85")
    spread_maximo: D = D("0.03")
    spread_relativo_maximo: D = D("0.08")
    profundidad_minima: D = D("500")
    # 4. Asignación
    # 25 %: con 20 $ son 5 $ por operación; con menos no se llega al mínimo del exchange.
    fraccion_por_operacion: D = D("0.25")
    max_cuota_profundidad: D = D("0.10")
    # Si es True, el efectivo nunca baja del suelo (capital - pérdida máxima):
    # aunque todas las posiciones abiertas valgan 0, se respeta el límite.
    reserva_de_seguridad: bool = True
    # 6 y 7. Salidas, respecto al coste con comisiones
    stop_loss: D = D("0.20")
    toma_beneficios: D = D("0.25")
    # Ritmo, en segundos
    pausa_vigilancia: int = 30
    pausa_escaneo: int = 300

    def __post_init__(self) -> None:
        if not 0 < self.fraccion_por_operacion <= MAX_FRACCION_MERCADO:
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
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        nombre, sep, valor = linea.strip().partition("=")
        if sep and not nombre.startswith("#"):
            os.environ.setdefault(nombre.strip(), valor.strip().strip("\"'"))
