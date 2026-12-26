"""Uso: python -m polybot {configurar|billetera|papel|real|informe|cerrar-todo}"""

from __future__ import annotations

import argparse
import socket
import sys
from decimal import Decimal as D
from decimal import InvalidOperation

from .config import MAX_FRACCION_MERCADO, MAX_PERDIDA_TOTAL, MAX_POSICIONES, RAIZ, cargar_env, limite_perdida
from .registro import Registro

FRASE = "OPERAR CON DINERO REAL"


def abrir(modo: str) -> Registro:
    return Registro(RAIZ / f"{modo}.db")


def pedir(texto: str) -> D:
    while True:
        try:
            n = D(input(texto).strip().replace("$", "").replace(",", "."))
            if n.is_finite() and n > 0:
                return n
        except InvalidOperation:
            pass
        print("Escribe una cantidad mayor que 0, por ejemplo 50")


def configurar(modo: str) -> None:
    reg = abrir(modo)
    if reg.posiciones() or reg.pendientes():
        raise SystemExit("Hay posiciones abiertas: ciérralas antes de cambiar los límites.")
    print(f"Configuración del modo {modo.upper()}\n")
    capital = pedir("¿Cuánto dinero ($) va a manejar el bot? ")
    tolera = pedir("¿Cuánto estás dispuesto a perder ($) como máximo? ")
    limite = limite_perdida(capital, tolera)
    print(f"\n- Máximo {MAX_POSICIONES} posiciones a la vez"
          f"\n- Máximo {capital * MAX_FRACCION_MERCADO:.2f} $ en un mercado"
          f"\n- Se cierra todo al perder {limite:.2f} $"
          + (f" (el {MAX_PERDIDA_TOTAL:.0%} del capital salta antes que tus {tolera:.2f} $)" if limite < tolera else ""))
    if input("\n¿Correcto? (sí/no) ").strip().lower() not in ("si", "sí", "s"):
        raise SystemExit("No se guardó nada.")
    reg.nueva_ronda(capital, limite)
    print("Guardado.")


def cuenta_real():
    from .bolsa import CuentaReal

    cargar_env()
    return CuentaReal()


def billetera() -> None:
    c = cuenta_real()
    try:
        motivo = c.puede_comprar()
        print(f"Billetera: {c.c.wallet} ({c.c.wallet_type})\nSaldo: {c.saldo():.2f} $")
        print(f"Posiciones abiertas: {len(c.condiciones_abiertas())}")
        print(f"NO puede operar: {motivo}" if motivo else "Puede operar: sí")
    finally:
        c.c.close()


def crear(modo: str, reg: Registro):
    from .bolsa import CuentaSimulada, Datos
    from .orquestador import Orquestador

    datos = Datos()
    return Orquestador(datos, cuenta_real() if modo == "real" else CuentaSimulada(datos), reg)


def bloquear(modo: str) -> socket.socket:
    """Impide dos bots a la vez sobre la misma cuenta en este ordenador."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 47811 if modo == "real" else 47812))
    except OSError:
        raise SystemExit(f"El modo {modo} ya está en marcha en otra ventana.") from None
    return s


def operar(modo: str) -> None:
    reg = abrir(modo)
    if not reg.configurado:
        raise SystemExit(f"Antes di cuánto estás dispuesto a perder: python -m polybot configurar {modo}")
    if reg.detenido and not reg.posiciones() and not reg.pendientes():
        raise SystemExit(f"El bot está detenido ({reg.detenido}). Para empezar otra ronda: "
                         f"python -m polybot configurar {modo}")
    candado = bloquear(modo)
    orq = crear(modo, reg)
    if modo == "real":
        saldo = orq.cuenta.saldo()
        if saldo < reg.efectivo:
            print(f"AVISO: la billetera tiene {saldo:.2f} $ y el bot cuenta con {reg.efectivo:.2f} $.")
            if not reg.posiciones() and not reg.pendientes():
                raise SystemExit("Ingresa la diferencia o vuelve a configurar con menos capital.")
        print(f"Capital {reg.capital:.2f} $ · se cierra todo al perder {reg.limite:.2f} $")
        # Con posiciones abiertas se arranca sin preguntar: lo urgente es vigilarlas.
        if not reg.posiciones() and input(f"Escribe «{FRASE}» para empezar: ").strip() != FRASE:
            raise SystemExit("Cancelado.")
    print("En marcha. Ctrl+C para parar (las posiciones quedarían abiertas y SIN vigilar).")
    try:
        orq.ejecutar()
    except KeyboardInterrupt:
        n = len(reg.posiciones())
        print(f"\nParado. Posiciones abiertas sin vigilar: {n}." + (
            f" Para cerrarlas: python -m polybot cerrar-todo {modo}" if n else ""))
    finally:
        candado.close()


def cerrar_todo(modo: str) -> None:
    reg = abrir(modo)
    if not reg.configurado:
        raise SystemExit("No hay nada que cerrar.")
    candado = bloquear(modo)
    reg.detener("cierre manual")
    try:
        crear(modo, reg).ejecutar()
    except KeyboardInterrupt:
        print(f"\nInterrumpido. Quedan {len(reg.posiciones())} posiciones abiertas.")
    finally:
        candado.close()


def informe(modo: str) -> None:
    reg = abrir(modo)
    if not reg.configurado:
        raise SystemExit(f"El modo {modo} aún no está configurado.")
    print(f"Capital {reg.capital:.2f} $ · patrimonio {reg.patrimonio:.2f} $ · "
          f"resultado {reg.patrimonio - reg.capital:+.2f} $ · límite de pérdida {reg.limite:.2f} $")
    if reg.detenido:
        print(f"DETENIDO: {reg.detenido}")
    for p in reg.posiciones():
        print(f"  abierta: «{p.resultado}» coste {p.coste:.2f} $, valor {p.valor:.2f} $ · {p.pregunta}")
    ruta = RAIZ / f"operaciones-{modo}.csv"
    print(f"{reg.exportar(ruta)} operaciones exportadas a {ruta}")


def main() -> None:
    p = argparse.ArgumentParser(prog="polybot", description="Ocho agentes para Polymarket")
    sub = p.add_subparsers(dest="orden", required=True)
    for nombre in ("configurar", "informe", "cerrar-todo"):
        sub.add_parser(nombre).add_argument("modo", choices=("papel", "real"))
    for nombre in ("billetera", "papel", "real"):
        sub.add_parser(nombre)
    a = p.parse_args()
    if a.orden in ("papel", "real"):
        operar(a.orden)
    elif a.orden == "billetera":
        billetera()
    else:
        {"configurar": configurar, "informe": informe, "cerrar-todo": cerrar_todo}[a.orden](a.modo)


if __name__ == "__main__":
    sys.exit(main())
