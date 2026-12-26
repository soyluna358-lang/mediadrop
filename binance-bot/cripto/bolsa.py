"""Conexión con Binance. Solo conoce datos públicos y la red de pruebas: no puede operar con dinero real."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal as D

from .config import COMISION

URL_DATOS = "https://data-api.binance.vision"  # precios reales, sin cuenta
URL_TESTNET = "https://testnet.binance.vision"  # dinero ficticio

TERMINADA = {"FILLED", "CANCELED", "REJECTED", "EXPIRED", "EXPIRED_IN_MATCH"}


class ErrorBinance(Exception):
    def __init__(self, estado: int, codigo: int, mensaje: str) -> None:
        super().__init__(f"{estado}/{codigo}: {mensaje}")
        self.estado, self.codigo = estado, codigo


@dataclass(frozen=True)
class Moneda:
    """Reglas de un par contra USDT."""

    simbolo: str
    base: str
    activa: bool
    paso: D  # la cantidad debe ser múltiplo de esto
    tick: D  # y el precio, de esto
    cantidad_minima: D
    importe_minimo: D

    def cantidad(self, q: D) -> D:
        return (q / self.paso).to_integral_value(ROUND_DOWN) * self.paso

    def precio(self, p: D) -> D:
        return (p / self.tick).to_integral_value(ROUND_DOWN) * self.tick


@dataclass(frozen=True)
class Libro:
    """(precio, cantidad), con el mejor precio primero en ambos lados."""

    compras: tuple[tuple[D, D], ...]
    ventas: tuple[tuple[D, D], ...]

    @staticmethod
    def cruzar(niveles, cantidad: D, acepta) -> tuple[D, D]:
        hecho, dinero = D(0), D(0)
        for precio, q in niveles:
            if not acepta(precio) or hecho >= cantidad:
                break
            q = min(q, cantidad - hecho)
            hecho, dinero = hecho + q, dinero + q * precio
        return hecho, dinero

    def comprar(self, cantidad: D, precio_max: D) -> tuple[D, D]:
        return self.cruzar(self.ventas, cantidad, lambda p: p <= precio_max)

    def vender(self, cantidad: D, precio_min: D = D(0)) -> tuple[D, D]:
        return self.cruzar(self.compras, cantidad, lambda p: p >= precio_min)


@dataclass(frozen=True)
class Resumen:
    """Últimas 24 h de un par."""

    simbolo: str
    volumen: D
    cambio: D  # en %
    operaciones: int


@dataclass(frozen=True)
class Vela:
    cierre: D
    volumen: D
    compras: D  # parte del volumen iniciada por compradores
    operaciones: int


@dataclass(frozen=True)
class Ejecucion:
    """`desconocida` = la orden pudo ejecutarse; hay que preguntar a Binance antes de seguir."""

    estado: str  # "ok" | "rechazada" | "desconocida"
    cantidad: D = D(0)  # comprada (ya sin comisión) o vendida
    dolares: D = D(0)  # gastados, o cobrados ya sin comisión
    comision: D = D(0)
    detalle: str = ""


class Cliente:
    def __init__(self, url: str, clave: str = "", secreto: str = "") -> None:
        self.url, self.clave, self.secreto = url, clave, secreto
        self.desfase: int | None = None
        self.no_antes = 0.0

    def pedir(self, metodo: str, ruta: str, firmar: bool = False, **params):
        if time.time() < self.no_antes:
            raise ErrorBinance(429, 0, "esperando por límite de peticiones")
        cabeceras = {"User-Agent": "cripto-bot"}
        if firmar:
            if self.desfase is None:  # el reloj del ordenador puede ir adelantado o atrasado
                self.desfase = self.pedir("GET", "/api/v3/time")["serverTime"] - int(time.time() * 1000)
            params |= {"recvWindow": 5000, "timestamp": int(time.time() * 1000) + self.desfase}
            cabeceras["X-MBX-APIKEY"] = self.clave
        consulta = urllib.parse.urlencode(params)
        if firmar:
            consulta += "&signature=" + hmac.new(self.secreto.encode(), consulta.encode(), hashlib.sha256).hexdigest()
        pet = urllib.request.Request(f"{self.url}{ruta}?{consulta}", method=metodo, headers=cabeceras)
        try:
            with urllib.request.urlopen(pet, timeout=15) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (418, 429):
                self.no_antes = time.time() + int(e.headers.get("Retry-After") or 60)
            try:
                cuerpo = json.load(e)
                codigo, mensaje = int(cuerpo["code"]), str(cuerpo["msg"])
            except Exception:
                codigo, mensaje = 0, e.reason
            if codigo == -1021:
                self.desfase = None
            raise ErrorBinance(e.code, codigo, mensaje) from None


def leer_moneda(s: dict) -> Moneda | None:
    f = {x["filterType"]: x for x in s["filters"]}
    if s["quoteAsset"] != "USDT" or "LOT_SIZE" not in f or "PRICE_FILTER" not in f:
        return None
    minimo = f.get("NOTIONAL") or f.get("MIN_NOTIONAL") or {}
    paso, tick = D(f["LOT_SIZE"]["stepSize"]), D(f["PRICE_FILTER"]["tickSize"])
    if paso <= 0 or tick <= 0:
        return None
    return Moneda(s["symbol"], s["baseAsset"],
                  s["status"] == "TRADING" and bool(s.get("isSpotTradingAllowed")),
                  paso.normalize(), tick.normalize(), D(f["LOT_SIZE"]["minQty"]),
                  D(minimo.get("minNotional", "10")))


class Datos:
    """Datos públicos. No necesita cuenta ni clave."""

    def __init__(self, cliente: Cliente | None = None) -> None:
        self.c = cliente or Cliente(URL_DATOS)
        self._monedas: dict[str, Moneda] = {}
        self._leidas = 0.0

    def monedas(self) -> dict[str, Moneda]:
        if time.time() - self._leidas > 3600:
            r = self.c.pedir("GET", "/api/v3/exchangeInfo", permissions="SPOT", showPermissionSets="false")
            self._monedas = {m.simbolo: m for s in r["symbols"] if (m := leer_moneda(s))}
            self._leidas = time.time()
        return self._monedas

    def resumenes(self) -> list[Resumen]:
        return [Resumen(t["symbol"], D(t["quoteVolume"]), D(t["priceChangePercent"]), int(t["count"]))
                for t in self.c.pedir("GET", "/api/v3/ticker/24hr") if t["symbol"].endswith("USDT")]

    def velas(self, simbolo: str, intervalo: str, n: int) -> list[Vela]:
        # Se pide una de más y se descarta la última, que aún no ha terminado.
        filas = self.c.pedir("GET", "/api/v3/klines", symbol=simbolo, interval=intervalo, limit=n + 1)[:-1]
        return [Vela(D(f[4]), D(f[7]), D(f[10]), int(f[8])) for f in filas]

    def libro(self, simbolo: str) -> Libro:
        r = self.c.pedir("GET", "/api/v3/depth", symbol=simbolo, limit=100)
        return Libro(*(tuple((D(p), D(q)) for p, q in r[k]) for k in ("bids", "asks")))


class CuentaPapel:
    """Precios reales, órdenes simuladas."""

    def __init__(self, datos: Datos) -> None:
        self.monedas, self.libro = datos.monedas, datos.libro

    def saldo(self) -> D | None:
        return None

    def comprar(self, m: Moneda, cantidad: D, precio_max: D, id: str) -> Ejecucion:
        hecho, gastado = self.libro(m.simbolo).comprar(cantidad, precio_max)
        if hecho < cantidad:
            return Ejecucion("rechazada", detalle="no hay cantidad suficiente a ese precio")
        return Ejecucion("ok", hecho * (1 - COMISION), gastado, gastado * COMISION)

    def vender(self, m: Moneda, cantidad: D, precio_min: D, id: str) -> Ejecucion:
        hecho, cobrado = self.libro(m.simbolo).vender(cantidad, precio_min)
        if hecho == 0:
            return Ejecucion("rechazada", detalle="no hay compradores")
        return Ejecucion("ok", hecho, cobrado * (1 - COMISION), cobrado * COMISION)

    def consultar(self, m: Moneda, id: str) -> Ejecucion:
        return Ejecucion("rechazada", detalle="simulación interrumpida")


class CuentaTestnet:
    """Órdenes auténticas en la red de pruebas de Binance, con dinero ficticio."""

    def __init__(self, cliente: Cliente | None = None) -> None:
        if cliente is None:
            clave, secreto = os.environ.get("BINANCE_TESTNET_KEY", ""), os.environ.get("BINANCE_TESTNET_SECRET", "")
            if not clave or not secreto:
                raise SystemExit("Faltan BINANCE_TESTNET_KEY o BINANCE_TESTNET_SECRET en .env (ver README, paso 3)")
            cliente = Cliente(URL_TESTNET, clave, secreto)
        self.c = cliente
        datos = Datos(cliente)
        self.monedas, self.libro = datos.monedas, datos.libro

    def saldo(self) -> D | None:
        cuenta = self.c.pedir("GET", "/api/v3/account", firmar=True, omitZeroBalances="true")
        return next((D(b["free"]) for b in cuenta["balances"] if b["asset"] == "USDT"), D(0))

    def comprar(self, m: Moneda, cantidad: D, precio_max: D, id: str) -> Ejecucion:
        return self._orden(m, "BUY", "FOK", cantidad, precio_max, id)  # todo o nada

    def vender(self, m: Moneda, cantidad: D, precio_min: D, id: str) -> Ejecucion:
        return self._orden(m, "SELL", "IOC", cantidad, precio_min, id)  # lo que se pueda

    def _orden(self, m: Moneda, lado: str, validez: str, cantidad: D, precio: D, id: str) -> Ejecucion:
        try:
            r = self.c.pedir("POST", "/api/v3/order", firmar=True, symbol=m.simbolo, side=lado, type="LIMIT",
                             timeInForce=validez, quantity=f"{cantidad:f}", price=f"{precio:f}",
                             newClientOrderId=id, newOrderRespType="FULL")
        except ErrorBinance as e:
            # Según Binance, con un 5xx (o los códigos -1006 y -1007) no se sabe si la orden entró.
            return Ejecucion("rechazada" if e.estado < 500 and e.codigo not in (-1006, -1007) else "desconocida", detalle=str(e))
        except Exception as e:
            return Ejecucion("desconocida", detalle=f"{type(e).__name__}: {e}")
        return self._leer(m, r)

    def consultar(self, m: Moneda, id: str) -> Ejecucion:
        try:
            return self._leer(m, self.c.pedir("GET", "/api/v3/order", firmar=True, symbol=m.simbolo,
                                              origClientOrderId=id))
        except ErrorBinance as e:
            if e.codigo == -2013:
                return Ejecucion("rechazada", detalle="Binance no tiene esa orden")
            raise

    @staticmethod
    def _leer(m: Moneda, r: dict) -> Ejecucion:
        cantidad, dolares = D(r["executedQty"]), D(r["cummulativeQuoteQty"])
        if r["status"] not in TERMINADA:
            return Ejecucion("desconocida", detalle=f"orden en estado {r['status']}")
        if cantidad <= 0:
            return Ejecucion("rechazada", detalle=f"sin ejecutar ({r['status']})")
        compra = r["side"] == "BUY"
        esperado = m.base if compra else "USDT"
        fills = r.get("fills")
        if fills and all(f["commissionAsset"] == esperado for f in fills):
            com = sum((D(f["commission"]) for f in fills), D(0))
        else:  # comisión en otra moneda, o consulta sin detalle: se estima
            com = (cantidad if compra else dolares) * COMISION
        if compra:
            return Ejecucion("ok", cantidad - com, dolares, com * dolares / cantidad)
        return Ejecucion("ok", cantidad, dolares - com, com)
