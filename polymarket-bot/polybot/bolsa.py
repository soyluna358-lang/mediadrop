"""Conexión con Polymarket. Es el único archivo que conoce el SDK oficial."""

from __future__ import annotations

import json
import os
import urllib.request
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal as D
from typing import Protocol

from polymarket import PublicClient, SecureClient
from polymarket import errors as err

from .modelos import Ejecucion, Libro, Mercado, Nivel, Operacion, Resultado

UNIDAD = D(10) ** 6  # el saldo llega en millonésimas
URL_REGION = "https://polymarket.com/api/geoblock"

# Fallos que ocurren antes de enviar la orden, o en los que el servidor la rechaza.
SIN_EJECUTAR = (err.UserInputError, err.InsufficientLiquidityError, err.SigningError,
                err.CancelledSigningError, err.InsufficientAllowanceError,
                err.TransactionFailedError, err.RateLimitError)


class Cuenta(Protocol):
    """Lo que necesitan los agentes para mover dinero, real o simulado."""

    def saldo(self) -> D | None: ...
    def participaciones(self, token: str) -> D | None: ...
    def condiciones_abiertas(self) -> set[str]: ...
    def puede_comprar(self) -> str: ...
    def comprar(self, token: str, dolares: D, gasto_max: D, precio_max: D) -> Ejecucion: ...
    def vender(self, token: str, partes: D, precio_min: D) -> Ejecucion: ...


def convertir_mercado(m) -> Mercado | None:
    si, no = m.outcomes.yes, m.outcomes.no
    if not (m.condition_id and si.token_id and no.token_id):
        return None
    tarifa = m.trading.fee_schedule if m.trading.fees_enabled else None
    estado = m.resolution.uma_resolution_status
    return Mercado(
        id=str(m.id), condicion=str(m.condition_id), pregunta=m.question or "",
        descripcion=m.description or "", fuente=m.resolution.source or "",
        eventos=tuple(str(e.id) for e in m.events),
        resultados=(Resultado(str(si.token_id), si.label, si.price),
                    Resultado(str(no.token_id), no.label, no.price)),
        cierre=m.state.end_date, cerrado=bool(m.state.closed),
        acepta_ordenes=bool(m.state.accepting_orders and m.state.enable_order_book),
        estado_resolucion=str(estado) if estado else None,
        volumen_24h=m.metrics.volume_24hr or D(0),
        tasa_comision=tarifa.rate if tarifa else D(0),
        exponente_comision=D(str(tarifa.exponent)) if tarifa else D(1))


def convertir_libro(b) -> Libro:
    # El SDK entrega el mejor precio al final; aquí se ordena explícitamente.
    compras = sorted((Nivel(n.price, n.size) for n in b.bids), key=lambda n: -n.precio)
    ventas = sorted((Nivel(n.price, n.size) for n in b.asks), key=lambda n: n.precio)
    return Libro(tuple(compras), tuple(ventas), b.tick_size, b.min_order_size, b.last_trade_price)


class Datos:
    """Datos públicos: no necesita billetera ni clave."""

    def __init__(self, cliente: PublicClient | None = None) -> None:
        self.c = cliente or PublicClient()

    def mercados_nuevos(self, dias: int, liquidez: D, limite: int) -> list[Mercado]:
        paginas = self.c.list_markets(
            closed=False, start_date_min=datetime.now(UTC) - timedelta(days=dias),
            liquidity_num_min=float(liquidez), order="volume24hr", ascending=False, page_size=100)
        salida: list[Mercado] = []
        for m in paginas.iter_items():
            if (convertido := convertir_mercado(m)) is not None:
                salida.append(convertido)
            if len(salida) >= limite:
                break
        return salida

    def mercado(self, id: str) -> Mercado | None:
        return convertir_mercado(self.c.get_market(id=id))

    def libro(self, token: str) -> Libro:
        return convertir_libro(self.c.get_order_book(asset_id=token))

    def operaciones(self, condicion: str, desde: datetime, limite: int = 2000) -> list[Operacion]:
        salida: list[Operacion] = []
        # taker_only evita contar dos veces cada cruce.
        for t in self.c.list_trades(condition_id=condicion, taker_only=True, page_size=500).iter_items():
            if t.timestamp < desde or len(salida) >= limite:
                break
            salida.append(Operacion(str(t.wallet).lower(), str(t.asset_id), str(t.side), t.size, t.price, t.timestamp))
        return salida

    def tiene_aclaraciones(self, mercado_id: str) -> bool:
        return bool(self.c.list_market_clarifications(market_ids=mercado_id, page_size=1).first_page().items)


class CuentaSimulada:
    """Modo papel: usa precios reales, pero no envía ninguna orden."""

    def __init__(self, datos: Datos) -> None:
        self.datos = datos

    def saldo(self) -> D | None:
        return None

    def participaciones(self, token: str) -> D | None:
        return None

    def condiciones_abiertas(self) -> set[str]:
        return set()

    def puede_comprar(self) -> str:
        return ""

    def comprar(self, token: str, dolares: D, gasto_max: D, precio_max: D) -> Ejecucion:
        partes, gastado = self.datos.libro(token).simular_compra(dolares, precio_max)
        if gastado < dolares * D("0.999"):
            return Ejecucion("rechazada", detalle="no hay suficientes participaciones a ese precio")
        return Ejecucion("ok", partes, gastado)

    def vender(self, token: str, partes: D, precio_min: D) -> Ejecucion:
        vendidas, ingreso = self.datos.libro(token).simular_venta(partes, precio_min)
        if vendidas == 0:
            return Ejecucion("rechazada", detalle="no hay compradores")
        return Ejecucion("ok", vendidas, ingreso)


def consultar_region() -> dict:
    pet = urllib.request.Request(URL_REGION, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(pet, timeout=15) as r:
        return json.load(r)


class CuentaReal:
    """Dinero real. La clave se lee del entorno y no se guarda ni se muestra."""

    def __init__(self, cliente=None, region=consultar_region) -> None:
        if cliente is None:
            clave = os.environ.get("POLYMARKET_PRIVATE_KEY", "")
            billetera = os.environ.get("POLYMARKET_DEPOSIT_WALLET", "")
            if not clave or not billetera:
                raise SystemExit("Faltan POLYMARKET_PRIVATE_KEY o POLYMARKET_DEPOSIT_WALLET en .env (ver README, paso 3)")
            cliente = SecureClient.create(private_key=clave, wallet=billetera)
        self.c = cliente
        self.region = region

    def saldo(self) -> D | None:
        return D(self.c.get_balance_allowance(asset_type="COLLATERAL").balance) / UNIDAD

    def participaciones(self, token: str) -> D | None:
        return D(self.c.get_balance_allowance(asset_type="CONDITIONAL", asset_id=token).balance) / UNIDAD

    def condiciones_abiertas(self) -> set[str]:
        return {str(p.condition_id) for p in self.c.list_positions(status="OPEN").iter_items()}

    def puede_comprar(self) -> str:
        """Texto vacío si se puede comprar; si no, el motivo. Ante la duda, no se compra."""
        try:
            region = self.region()
            if region.get("blocked") is not False:
                return f"Polymarket no permite operar desde esta región ({region.get('country', '?')})"
            if self.c.get_closed_only_mode():
                return "la cuenta está en modo de solo cierre"
        except Exception as e:
            return f"no se pudo comprobar si la cuenta puede operar ({type(e).__name__})"
        return ""

    def comprar(self, token: str, dolares: D, gasto_max: D, precio_max: D) -> Ejecucion:
        # FOK: o se compra todo o nada, para no quedar con un resto imposible de vender.
        return self._enviar("BUY", asset_id=token, side="BUY", amount=dolares.quantize(D("0.01"), ROUND_DOWN),
                            max_spend=gasto_max, max_price=precio_max, order_type="FOK")

    def vender(self, token: str, partes: D, precio_min: D) -> Ejecucion:
        # FAK: vende lo que se pueda ahora; el resto se reintenta en el siguiente ciclo.
        return self._enviar("SELL", asset_id=token, side="SELL", shares=partes.quantize(D("0.01"), ROUND_DOWN),
                            min_price=precio_min, order_type="FAK")

    def _enviar(self, lado: str, **orden) -> Ejecucion:
        try:
            r = self.c.place_market_order(**orden)
        except SIN_EJECUTAR as e:
            return Ejecucion("rechazada", detalle=f"{type(e).__name__}: {e}")
        except err.RequestRejectedError as e:
            return Ejecucion("rechazada" if 400 <= e.status < 500 and e.status != 408 else "desconocida",
                             detalle=str(e))
        except Exception as e:  # corte de red, respuesta ilegible...: la orden pudo entrar
            return Ejecucion("desconocida", detalle=f"{type(e).__name__}: {e}")
        if not r.ok:
            return Ejecucion("desconocida" if r.code == "unknown" else "rechazada", detalle=r.message)
        partes, dolares = ((r.taking_amount, r.making_amount) if lado == "BUY"
                           else (r.making_amount, r.taking_amount))
        if r.status != "matched" or partes <= 0 or dolares <= 0:
            return Ejecucion("desconocida", detalle=f"orden en estado {r.status}")
        return Ejecucion("ok", partes, dolares)
