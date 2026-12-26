"""Agentes 1 a 7. Cada uno hace una sola cosa; el 8 (Registro) está en registro.py."""

from __future__ import annotations

import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal as D

from .config import MAX_FRACCION_MERCADO, MAX_POSICIONES, Ajustes
from .modelos import Ejecucion, Libro, Mercado, Operacion, Plan, Resultado, comision
from .registro import Posicion, Registro


class Escaner:
    """1. Busca mercados nuevos. No tiene acceso a la cuenta: no puede comprar."""

    def __init__(self, datos, aj: Ajustes) -> None:
        self.datos, self.aj = datos, aj

    def buscar(self) -> list[Mercado]:
        return [m for m in self.datos.mercados_nuevos(
                    self.aj.dias_mercado_nuevo, self.aj.liquidez_minima, self.aj.max_candidatos)
                if m.acepta_ordenes and not m.cerrado]


@dataclass(frozen=True)
class Volumen:
    fiable: bool
    motivo: str
    favorito: Resultado | None = None
    presion: D = D(0)


class AnalisisVolumen:
    """2. Busca señales de volumen artificial y mira hacia dónde va el dinero restante.

    Es una heurística: no puede demostrar que varias billeteras sean de personas distintas.
    """

    def __init__(self, datos, aj: Ajustes) -> None:
        self.datos, self.aj = datos, aj

    def analizar(self, m: Mercado) -> Volumen:
        return self.evaluar(m, self.datos.operaciones(m.condicion, datetime.now(UTC) - timedelta(hours=24)))

    def evaluar(self, m: Mercado, ops: list[Operacion]) -> Volumen:
        total = sum((o.dolares for o in ops), D(0))
        if total < self.aj.volumen_real_minimo:
            return Volumen(False, f"solo {total:.0f} $ en 24 h")
        por_billetera: dict[str, D] = defaultdict(D)
        lados: dict[tuple[str, str], dict[str, D]] = defaultdict(lambda: defaultdict(D))
        for o in ops:
            por_billetera[o.billetera] += o.dolares
            lados[o.billetera, o.token][o.lado] += o.dolares
        if len(por_billetera) < self.aj.billeteras_minimas:
            return Volumen(False, f"solo {len(por_billetera)} billeteras distintas")
        cuota = max(por_billetera.values()) / total
        if cuota > self.aj.max_cuota_billetera:
            return Volumen(False, f"una billetera mueve el {cuota:.0%} del volumen")
        # Volumen circular: la misma billetera compra y vende lo mismo.
        circular = sum((2 * min(v["BUY"], v["SELL"]) for v in lados.values()), D(0)) / total
        if circular > self.aj.max_volumen_circular:
            return Volumen(False, f"{circular:.0%} del volumen es compra y venta de la misma billetera")
        neto = {r.token: D(0) for r in m.resultados}
        for (_, token), v in lados.items():
            if token in neto:
                neto[token] += v["BUY"] - v["SELL"]
        a, b = m.resultados
        presion = (neto[a.token] - neto[b.token]) / total
        if abs(presion) < self.aj.min_presion_compradora:
            return Volumen(False, "el dinero no se inclina con claridad hacia ningún lado")
        return Volumen(True, "volumen aparentemente real", a if presion > 0 else b, abs(presion))


AMBIGUO = re.compile(
    r"sole(ly)? (at )?(the )?discretion|at (the|our|its) discretion|subjective|in the spirit of|"
    r"rules (may|might|can) (change|be updated)|to be (determined|announced)|\btbd\b", re.I)
CRITERIO = re.compile(r"resolution source|will resolve|resolves? (to|based|according)", re.I)


class EvaluacionRiesgos:
    """3. Veta mercados con reglas poco claras, liquidación dudosa o libro extraño."""

    def __init__(self, datos, aj: Ajustes) -> None:
        self.datos, self.aj = datos, aj

    def reglas(self, m: Mercado) -> list[str]:
        mal = []
        if len(m.descripcion.strip()) < 100:
            mal.append("reglas demasiado breves")
        elif not CRITERIO.search(m.descripcion):
            mal.append("las reglas no dicen cómo se resuelve")
        if AMBIGUO.search(m.descripcion):
            mal.append("reglas ambiguas")
        return mal

    def liquidacion(self, m: Mercado) -> list[str]:
        mal = []
        if m.cerrado or not m.acepta_ordenes:
            mal.append("no acepta órdenes")
        if m.estado_resolucion:
            mal.append(f"resolución ya iniciada ({m.estado_resolucion})")
        if m.cierre is None:
            mal.append("sin fecha de cierre")
        else:
            falta = m.cierre - datetime.now(UTC)
            if falta < timedelta(hours=self.aj.horas_minimas_cierre):
                mal.append("cierra demasiado pronto")
            elif falta > timedelta(days=self.aj.dias_maximos_cierre):
                mal.append("cierra demasiado tarde")
        return mal

    def libro(self, libro: Libro, contrario: Libro) -> list[str]:
        c, v = libro.mejor_compra, libro.mejor_venta
        if c is None or v is None:
            return ["libro vacío en un lado"]
        if c >= v:
            return ["libro cruzado"]
        mal, spread = [], v - c
        if not self.aj.precio_minimo <= v <= self.aj.precio_maximo:
            mal.append(f"precio extremo ({v})")
        if spread > self.aj.spread_maximo or spread / v > self.aj.spread_relativo_maximo:
            mal.append(f"diferencia compra-venta alta ({spread})")
        if min(libro.profundidad("compras"), libro.profundidad("ventas")) < self.aj.profundidad_minima:
            mal.append("poca profundidad")
        if libro.ultimo is not None and abs(libro.ultimo - (c + v) / 2) > D("0.10"):
            mal.append("último precio muy lejos del libro")
        if contrario.mejor_venta is None or not D("0.98") <= v + contrario.mejor_venta <= D("1.06"):
            mal.append("los precios de ambos resultados no cuadran")
        return mal

    def evaluar(self, m: Mercado, favorito: Resultado) -> tuple[list[str], Libro | None]:
        mal = self.reglas(m) + self.liquidacion(m)
        if mal:
            return mal, None
        if self.datos.tiene_aclaraciones(m.id):
            return ["las reglas tuvieron aclaraciones posteriores"], None
        contrario = next(r for r in m.resultados if r.token != favorito.token)
        libro = self.datos.libro(favorito.token)
        return self.libro(libro, self.datos.libro(contrario.token)), libro


class AsignacionPosiciones:
    """4. Decide cuánto invertir, siempre dentro de los límites fijos."""

    def __init__(self, reg: Registro, cuenta, aj: Ajustes) -> None:
        self.reg, self.cuenta, self.aj = reg, cuenta, aj

    def planificar(self, m: Mercado, r: Resultado, libro: Libro) -> tuple[Plan | None, str]:
        posiciones = self.reg.posiciones()
        externas = self.cuenta.condiciones_abiertas()
        abiertas = {p.condicion for p in posiciones} | externas
        if len(abiertas) >= MAX_POSICIONES:
            return None, f"ya hay {len(abiertas)} posiciones abiertas"
        if m.condicion in abiertas or self.reg.ya_operado(m.condicion):
            return None, "ya se operó en este mercado"
        if set(m.eventos) & {e for p in posiciones for e in p.eventos}:
            return None, "ya hay una posición en el mismo evento"

        patrimonio, efectivo = self.reg.patrimonio, self.reg.efectivo
        topes = [patrimonio * self.aj.fraccion_por_operacion, patrimonio * MAX_FRACCION_MERCADO,
                 efectivo, libro.profundidad("ventas") * self.aj.max_cuota_profundidad]
        if self.aj.reserva_de_seguridad:
            topes.append(efectivo - (self.reg.capital - self.reg.limite))
        if (saldo := self.cuenta.saldo()) is not None:
            topes += [saldo, saldo * MAX_FRACCION_MERCADO]
        gasto = min(topes).quantize(D("0.01"), ROUND_DOWN)

        venta = libro.mejor_venta
        precio_max = min(venta + max(libro.tick, D("0.01")), 1 - libro.tick)
        # Margen para que, tras comprar, la posición siga siendo vendible.
        minimo = max(D(1), libro.minimo * precio_max * D("1.2"))
        if gasto < minimo:
            return None, f"el importe permitido ({gasto:.2f} $) no llega al mínimo ({minimo:.2f} $)"
        return Plan(m, r, libro, gasto, precio_max), ""


class Ejecutor:
    """5. El único agente que envía órdenes. Vuelve a comprobar los límites antes de comprar."""

    ESPERA_CONCILIAR = 60
    ESPERA_DESCARTAR = 600

    def __init__(self, datos, cuenta, reg: Registro) -> None:
        self.datos, self.cuenta, self.reg = datos, cuenta, reg

    def comprar(self, plan: Plan) -> Ejecucion:
        m, r = plan.mercado, plan.resultado
        if self.reg.detenido or self.reg.pendientes():
            return Ejecucion("rechazada", detalle="compras bloqueadas")
        if len(self.reg.posiciones()) >= MAX_POSICIONES or self.reg.ya_operado(m.condicion):
            return Ejecucion("rechazada", detalle="límite de posiciones")
        if plan.gasto_maximo > min(self.reg.patrimonio * MAX_FRACCION_MERCADO, self.reg.efectivo):
            return Ejecucion("rechazada", detalle="supera la mitad del saldo o el efectivo")
        # La comisión va aparte del importe: se descuenta para no pasarse del gasto máximo.
        recargo = max(m.comision(1 / p, p) for p in (plan.libro.mejor_venta, plan.precio_maximo))
        importe = (plan.gasto_maximo / (1 + recargo)).quantize(D("0.01"), ROUND_DOWN)
        antes = self.cuenta.participaciones(r.token) or D(0)
        self.reg.abrir_pendiente(
            token=r.token, lado="COMPRA", antes=antes, dolares=importe, precio=plan.precio_maximo,
            motivo="flujo comprador", condicion=m.condicion, mercado_id=m.id, pregunta=m.pregunta,
            resultado=r.nombre, eventos=",".join(m.eventos), tasa=m.tasa_comision, exponente=m.exponente_comision)
        ej = self.cuenta.comprar(r.token, importe, plan.gasto_maximo, plan.precio_maximo)
        self._cerrar(r.token, ej)
        return ej

    def vender(self, pos: Posicion, motivo: str) -> Ejecucion:
        if any(p["token"] == pos.token for p in self.reg.pendientes()):
            return Ejecucion("rechazada", detalle="hay una orden pendiente de confirmar")
        libro = self.datos.libro(pos.token)
        if libro.mejor_compra is None:
            return Ejecucion("rechazada", detalle="no hay compradores")
        antes = self.cuenta.participaciones(pos.token)
        cantidad = pos.participaciones if antes is None else min(pos.participaciones, antes)
        if cantidad < D("0.01"):
            return Ejecucion("rechazada", detalle="la billetera aún no muestra las participaciones")
        # Hasta un 10 % por debajo del mejor comprador; lo que no entre se reintenta.
        minimo = max((libro.mejor_compra * D("0.9") // libro.tick) * libro.tick, libro.tick)
        self.reg.abrir_pendiente(
            token=pos.token, lado="VENTA", antes=antes or D(0), dolares=D(0), precio=minimo, motivo=motivo,
            condicion=pos.condicion, mercado_id=pos.mercado_id, pregunta=pos.pregunta,
            resultado=pos.resultado, eventos=",".join(pos.eventos), tasa=pos.tasa, exponente=pos.exponente)
        ej = self.cuenta.vender(pos.token, cantidad, minimo)
        self._cerrar(pos.token, ej)
        return ej

    def _cerrar(self, token: str, ej: Ejecucion) -> None:
        if ej.estado == "rechazada":
            self.reg.cerrar_pendiente(token)
            self.reg.avisar("Ejecutor", f"Orden rechazada: {ej.detalle}")
        elif ej.estado == "ok":
            self._anotar(token, ej.participaciones, ej.dolares)
        else:
            self.reg.avisar("Ejecutor", f"No se sabe si la orden entró ({ej.detalle}); se comprobará en la billetera")

    def _anotar(self, token: str, partes: D, dolares: D) -> None:
        p = next(x for x in self.reg.pendientes() if x["token"] == token)
        com = comision(partes, dolares / partes, D(p["tasa"]), D(p["exponente"]))
        if p["lado"] == "COMPRA":
            self.reg.anotar_compra(p, partes, dolares, com)
        else:
            pos = next(x for x in self.reg.posiciones() if x.token == token)
            self.reg.anotar_venta(pos, partes, dolares, com, p["motivo"])

    def conciliar(self) -> None:
        """Averigua en la billetera qué pasó con las órdenes sin respuesta clara."""
        for p in self.reg.pendientes():
            edad = time.time() - p["momento"]
            if edad < self.ESPERA_CONCILIAR:
                continue
            ahora = self.cuenta.participaciones(p["token"])
            if ahora is None:  # simulación interrumpida: nunca salió una orden
                self.reg.cerrar_pendiente(p["token"])
                continue
            cambio = ahora - D(p["antes"])
            if p["lado"] == "VENTA":
                cambio = -cambio
            if cambio >= D("0.01"):
                # Estimación prudente: compra al importe completo, venta al precio mínimo.
                dolares = D(p["dolares"]) if p["lado"] == "COMPRA" else cambio * D(p["precio"])
                self.reg.avisar("Ejecutor", "La orden sí se ejecutó; se anota con importe estimado")
                self._anotar(p["token"], cambio, dolares)
            elif edad > self.ESPERA_DESCARTAR:
                self.reg.cerrar_pendiente(p["token"])
                self.reg.avisar("Ejecutor", "La orden sin respuesta no se ejecutó")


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
