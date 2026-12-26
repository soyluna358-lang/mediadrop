"""Uso: python -m cripto {configurar|iniciar|informe|cerrar-todo} {papel|testnet}"""

from __future__ import annotations

import argparse
import socket
import sys
from decimal import Decimal as D
from decimal import InvalidOperation

from .bolsa import CuentaPapel, CuentaTestnet, Datos
from .config import MAX_FRACCION_MONEDA, MAX_PERDIDA_TOTAL, MAX_POSICIONES, RAIZ, cargar_env, limite_perdida
from .orquestador import Orquestador
from .registro import Registro


def pedir(texto: str) -> D:
    while True:
        try:
            n = D(input(texto).strip().replace("$", "").replace(",", "."))
            if n.is_finite() and n > 0:
                return n
        except InvalidOperation:
            pass
        print("Escribe una cantidad mayor que 0, por ejemplo 20")


def configurar(modo: str, reg: Registro) -> None:
    if reg.posiciones() or reg.pendientes():
        raise SystemExit(f"Hay posiciones abiertas. Ciérralas antes: python -m cripto cerrar-todo {modo}")
    print(f"Modo {modo.upper()}: el dinero es ficticio.\n")
    capital = pedir("¿Con cuánto dinero ($) simula el bot? ")
    tolera = pedir("¿Cuánto estás dispuesto a perder ($) como máximo? ")
    limite = limite_perdida(capital, tolera)
    print(f"\n- Máximo {MAX_POSICIONES} posiciones a la vez"
          f"\n- Máximo {capital * MAX_FRACCION_MONEDA:.2f} $ en una moneda"
          f"\n- Se cierra todo al perder {limite:.2f} $"
          + (f" (el {MAX_PERDIDA_TOTAL:.0%} del capital salta antes que tus {tolera:.2f} $)" if limite < tolera else ""))
    if input("\n¿Correcto? (sí/no) ").strip().lower() not in ("si", "sí", "s"):
        raise SystemExit("No se guardó nada.")
    reg.nueva_ronda(capital, limite)
    print(f"Guardado. Para empezar: python -m cripto iniciar {modo}")


def iniciar(modo: str, reg: Registro, cerrar: bool = False) -> None:
    if not reg.configurado:
        raise SystemExit(f"Antes di cuánto estás dispuesto a perder: python -m cripto configurar {modo}")
    if reg.detenido and not cerrar and not reg.posiciones() and not reg.pendientes():
        raise SystemExit(f"El bot está detenido ({reg.detenido}). Para otra ronda: python -m cripto configurar {modo}")
    candado = socket.socket()  # impide dos bots a la vez sobre los mismos datos
    try:
        candado.bind(("127.0.0.1", 47813 if modo == "papel" else 47814))
    except OSError:
        raise SystemExit(f"El modo {modo} ya está en marcha en otra ventana. Páralo antes con Ctrl+C.") from None
    if cerrar:
        reg.detener("cierre manual")
    datos = Datos()
    if modo == "testnet":
        cargar_env()
        cuenta = CuentaTestnet()
    else:
        cuenta = CuentaPapel(datos)
    print(f"En marcha en modo {modo.upper()} (dinero ficticio). Ctrl+C para parar.")
    try:
        Orquestador(datos, cuenta, reg).ejecutar()
    except KeyboardInterrupt:
        print(f"\nParado. Posiciones abiertas sin vigilar: {len(reg.posiciones())}")
    finally:
        candado.close()


def informe(modo: str, reg: Registro) -> None:
    if not reg.configurado:
        raise SystemExit(f"El modo {modo} aún no está configurado.")
    print(f"Capital {reg.capital:.2f} $ · patrimonio {reg.patrimonio:.2f} $ · resultado "
          f"{reg.patrimonio - reg.capital:+.2f} $ · límite de pérdida {reg.limite:.2f} $")
    if reg.detenido:
        print(f"DETENIDO: {reg.detenido}")
    for p in reg.posiciones():
        print(f"  abierta: {p.simbolo} coste {p.coste:.2f} $, valor {p.valor:.2f} $")
    ruta = RAIZ / f"operaciones-{modo}.csv"
    print(f"{reg.exportar(ruta)} operaciones exportadas a {ruta}")


def main() -> None:
    p = argparse.ArgumentParser(prog="cripto", description="Ocho agentes para Binance, en modo de prueba")
    p.add_argument("orden", choices=("configurar", "iniciar", "informe", "cerrar-todo"))
    p.add_argument("modo", choices=("papel", "testnet"))
    a = p.parse_args()
    reg = Registro(RAIZ / f"{a.modo}.db")
    if a.orden == "cerrar-todo":
        iniciar(a.modo, reg, cerrar=True)
    else:
        {"configurar": configurar, "iniciar": iniciar, "informe": informe}[a.orden](a.modo, reg)


if __name__ == "__main__":
    sys.exit(main())
