"""Agentes 1 a 7. Cada uno hace una sola cosa; el 8 (Registro) está en registro.py."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from decimal import Decimal as D

from .bolsa import Ejecucion, Libro, Moneda, Resumen, Vela
from .config import MAX_FRACCION_MONEDA, MAX_POSICIONES, Ajustes
from .registro import Posicion, Registro

# Monedas que siguen al dólar u otro activo: no tiene sentido esperar que suban.
ESTABLES = {"U", "USDC", "FDUSD", "TUSD", "USDP", "DAI", "USDE", "USD1", "BFUSD", "XUSD", "USDS", "PYUSD", "RLUSD", "BUSD",
            "EUR", "EURI", "AEUR", "GBP", "TRY", "BRL", "ARS", "PAXG", "XAUT", "WBTC", "WBETH", "BNSOL"}


class Escaner:
    """1. Busca monedas con mucho movimiento. No tiene acceso a la cuenta: no puede comprar."""

    def __init__(self, datos, aj: Ajustes) -> None:
        self.datos, self.aj = datos, aj

    def buscar(self) -> list[tuple[Moneda, Resumen]]:
        monedas = self.datos.monedas()
        validas = [(monedas[r.simbolo], r) for r in self.datos.resumenes()
                   if r.simbolo in monedas and monedas[r.simbolo].activa
                   and monedas[r.simbolo].base not in ESTABLES and r.volumen >= self.aj.volumen_minimo]
        return sorted(validas, key=lambda x: -x[1].volumen)[:self.aj.max_candidatos]


class AnalisisVolumen:
    """2. Descarta volumen sospechoso y exige que predominen los compradores y suba el precio.

    Es una heurística: con datos públicos no se puede demostrar quién está detrás.
    """

    def __init__(self, datos, aj: Ajustes) -> None:
        self.datos, self.aj = datos, aj

    def problemas(self, m: Moneda, r: Resumen) -> list[str]:
        return self.evaluar(self.datos.velas(m.simbolo, "1h", 168), r)

    def evaluar(self, velas: list[Vela], r: Resumen) -> list[str]:
        if len(velas) < 168:
            return ["no hay una semana de datos"]
        mal, dia = [], velas[-24:]
        total = sum((v.volumen for v in dia), D(0))
        if total <= 0:
            return ["sin volumen"]
        if r.operaciones < self.aj.operaciones_minimas:
            mal.append("pocas operaciones para tanto volumen")
        if max(v.volumen for v in dia) / total > self.aj.max_cuota_hora:
            mal.append("casi todo el volumen es de una sola hora")
        cuota = sum((v.compras for v in dia), D(0)) / total
        if cuota < self.aj.min_cuota_compradora:
            mal.append(f"no predominan los compradores ({cuota:.1%})")
        if velas[-1].cierre <= sum((v.cierre for v in velas), D(0)) / len(velas):
            mal.append("precio por debajo de su media semanal")
        return mal


class EvaluacionRiesgos:
    """3. Veta monedas recientes, movimientos bruscos y libros de órdenes extraños."""

    def __init__(self, datos, aj: Ajustes) -> None:
        self.datos, self.aj = datos, aj

    def problemas(self, m: Moneda, r: Resumen) -> list[str]:
        mal = []
        if abs(r.cambio) > self.aj.max_cambio_24h:
            mal.append(f"movimiento brusco en 24 h ({r.cambio:+.1f} %)")
        mal += self.libro(self.datos.libro(m.simbolo))
        if not mal and len(self.datos.velas(m.simbolo, "1d", self.aj.dias_minimos_cotizando)) < self.aj.dias_minimos_cotizando:
            mal.append("cotiza desde hace poco")
        return mal

    def libro(self, b: Libro) -> list[str]:
        if not b.compras or not b.ventas:
            return ["libro vacío en un lado"]
        c, v = b.compras[0][0], b.ventas[0][0]
        if c >= v:
            return ["libro cruzado"]
        mal = []
        if (v - c) / v > self.aj.spread_maximo:
            mal.append("diferencia compra-venta alta")
        cerca = [sum((p * q for p, q in lado if abs(p - lado[0][0]) <= lado[0][0] * D("0.01")), D(0))
                 for lado in (b.compras, b.ventas)]
        if min(cerca) < self.aj.profundidad_minima:
            mal.append("poca profundidad")
        return mal


@dataclass(frozen=True)
class Plan:
    moneda: Moneda  # con las reglas de la cuenta donde se va a operar
    cantidad: D
    precio_maximo: D


class AsignacionPosiciones:
    """4. Decide cuánto invertir, siempre dentro de los límites fijos."""

    def __init__(self, reg: Registro, cuenta, aj: Ajustes) -> None:
        self.reg, self.cuenta, self.aj = reg, cuenta, aj

    def planificar(self, simbolo: str) -> tuple[Plan | None, str]:
        posiciones = self.reg.posiciones()
        if len(posiciones) >= MAX_POSICIONES:
            return None, "ya hay 3 posiciones abiertas"
        if any(p.simbolo == simbolo for p in posiciones) or self.reg.operada_hace_poco(simbolo, self.aj.horas_sin_repetir):
            return None, "ya se operó hace poco"
        m = self.cuenta.monedas().get(simbolo)
        if m is None or not m.activa:
            return None, "no se puede operar en esta cuenta"
        libro = self.cuenta.libro(simbolo)
        if not libro.compras or not libro.ventas:
            return None, "sin precios"
        venta = libro.ventas[0][0]
        if (venta - libro.compras[0][0]) / venta > D("0.01"):
            return None, "diferencia compra-venta excesiva al ir a comprar"

        patrimonio = self.reg.patrimonio
        topes = [patrimonio * self.aj.fraccion_por_operacion, patrimonio * MAX_FRACCION_MONEDA, self.reg.efectivo]
        if (saldo := self.cuenta.saldo()) is not None:
            topes.append(saldo)
        gasto = min(topes)
        precio = m.precio(venta * D("1.002"))
        if precio < venta:
            precio = venta
        cantidad = m.cantidad(gasto / precio)
        # Si salta el stop-loss, lo que quede debe seguir superando el mínimo para vender.
        minimo = m.importe_minimo * D("1.15") / (1 - self.aj.stop_loss)
        if cantidad < m.cantidad_minima or cantidad * venta < minimo:
            return None, f"{gasto:.2f} $ no alcanzan (mínimo seguro {minimo:.2f} $)"
        if m.paso * venta > gasto * self.aj.max_cuota_paso:
            return None, "con este importe se perdería demasiado por redondeo"
        return Plan(m, cantidad, precio), ""


class Ejecutor:
    """5. El único agente que envía órdenes. Vuelve a comprobar los límites antes de comprar."""

    ESPERA_CONCILIAR = 60

    def __init__(self, cuenta, reg: Registro) -> None:
        self.cuenta, self.reg = cuenta, reg

    def comprar(self, plan: Plan) -> Ejecucion:
        s = plan.moneda.simbolo
        if self.reg.detenido or self.reg.pendientes():
            return Ejecucion("rechazada", detalle="compras bloqueadas")
        if len(self.reg.posiciones()) >= MAX_POSICIONES:
            return Ejecucion("rechazada", detalle="límite de posiciones")
        if plan.cantidad * plan.precio_maximo > min(self.reg.patrimonio * MAX_FRACCION_MONEDA, self.reg.efectivo):
            return Ejecucion("rechazada", detalle="supera la mitad del saldo o el efectivo")
        id = uuid.uuid4().hex
        self.reg.abrir_pendiente(s, id, "COMPRA", "impulso comprador")
        ej = self.cuenta.comprar(plan.moneda, plan.cantidad, plan.precio_maximo, id)
        self._cerrar(plan.moneda, ej)
        return ej

    def vender(self, p: Posicion, motivo: str) -> None:
        if any(x["simbolo"] == p.simbolo for x in self.reg.pendientes()):
            return
        m = self.cuenta.monedas()[p.simbolo]
        libro = self.cuenta.libro(p.simbolo)
        if not libro.compras:
            self.reg.avisar("Ejecutor", f"{p.simbolo}: no hay compradores; se reintentará")
            return
        compra, cantidad = libro.compras[0][0], m.cantidad(p.cantidad)
        if cantidad < m.cantidad_minima or cantidad * compra < m.importe_minimo:
            self.reg.avisar("Ejecutor", f"{p.simbolo}: el resto es menor que el mínimo de venta y se da por perdido")
            self.reg.anotar_venta(p, p.cantidad, D(0), D(0), "resto invendible", m.paso)
            return
        id = uuid.uuid4().hex
        self.reg.abrir_pendiente(p.simbolo, id, "VENTA", motivo)
        # Hasta un 2 % por debajo del mejor comprador; lo que no entre se reintenta.
        self._cerrar(m, self.cuenta.vender(m, cantidad, max(m.precio(compra * D("0.98")), m.tick), id))

    def _cerrar(self, m: Moneda, ej: Ejecucion) -> None:
        if ej.estado == "rechazada":
            self.reg.cerrar_pendiente(m.simbolo)
            self.reg.avisar("Ejecutor", f"{m.simbolo}: orden rechazada ({ej.detalle})")
        elif ej.estado == "desconocida":
            self.reg.avisar("Ejecutor", f"{m.simbolo}: no se sabe si la orden entró ({ej.detalle}); se consultará")
        else:
            p = next(x for x in self.reg.pendientes() if x["simbolo"] == m.simbolo)
            if p["lado"] == "COMPRA":
                self.reg.anotar_compra(m.simbolo, ej.cantidad, ej.dolares, ej.comision, p["motivo"])
            else:
                pos = next(x for x in self.reg.posiciones() if x.simbolo == m.simbolo)
                self.reg.anotar_venta(pos, ej.cantidad, ej.dolares, ej.comision, p["motivo"], m.paso)

    def conciliar(self) -> None:
        """Pregunta a Binance qué pasó con las órdenes sin respuesta clara."""
        for p in self.reg.pendientes():
            if time.time() - p["momento"] < self.ESPERA_CONCILIAR:
                continue
            try:
                m = self.cuenta.monedas()[p["simbolo"]]
                self._cerrar(m, self.cuenta.consultar(m, p["id"]))
            except Exception as e:
                self.reg.avisar("Ejecutor", f"{p['simbolo']}: aún sin confirmar ({type(e).__name__}: {e})")


class GuardianStopLoss:
    """6. Vende si una posición cae demasiado y lo cierra todo si se llega al límite total."""

    def __init__(self, reg: Registro, aj: Ajustes) -> None:
        self.reg, self.aj = reg, aj

    def limite_total_superado(self) -> bool:
        return self.reg.capital - self.reg.patrimonio >= self.reg.limite

    def debe_vender(self, p: Posicion) -> bool:
        return p.valor <= p.coste * (1 - self.aj.stop_loss)


class TomaBeneficios:
    """7. Vende cuando la ganancia, ya descontadas comisiones, llega al objetivo."""

    def __init__(self, aj: Ajustes) -> None:
        self.aj = aj

    def debe_vender(self, p: Posicion) -> bool:
        return p.valor >= p.coste * (1 + self.aj.toma_beneficios)
