import json
import threading
from decimal import Decimal as D
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from cripto.agentes import AnalisisVolumen, EvaluacionRiesgos
from cripto.bolsa import (Cliente, CuentaPapel, CuentaTestnet, Datos, Ejecucion, Libro, Moneda, Resumen, Vela)
from cripto.config import Ajustes, limite_perdida
from cripto.orquestador import Orquestador
from cripto.registro import Registro


def moneda(s, paso="0.001"):
    return Moneda(s + "USDT", s, True, D(paso), D("0.01"), D(paso), D(5))


def libro(precio=100, q=100000):
    p = D(str(precio))
    return Libro(((p, D(q)),), ((p + D("0.01"), D(q)),))


def velas(n=168, compras="0.55", sube=True):
    return [Vela(D(100 + (i if sube else -i) * D("0.01")), D(1000), D(1000) * D(compras), 5000) for i in range(n)]


class Falsos:
    def __init__(self):
        self.ms = {f"{s}USDT": moneda(s) for s in ("AAA", "BBB", "CCC", "DDD", "USDC")}
        self.precios = {}

    def monedas(self): return self.ms
    def resumenes(self): return [Resumen(s, D(10) ** 9, D(2), 10 ** 6) for s in self.ms]
    def velas(self, s, intervalo, n): return velas(n)

    def libro(self, s):
        b = self.precios.get(s, libro())
        if isinstance(b, Exception):
            raise b
        return b


def bot(capital=20, tolera=20, cuenta=None, **aj):
    d = Falsos()
    reg = Registro(":memory:", silencioso=True)
    reg.nueva_ronda(D(capital), limite_perdida(D(capital), D(tolera)))
    return Orquestador(d, cuenta(d) if cuenta else CuentaPapel(d), reg, Ajustes(**aj), pausa=lambda s: None)


# --- límites ---
def test_con_20_dolares_abre_dos_posiciones_de_unos_8():
    b = bot()
    for _ in range(6):
        b.ciclo(True)
    ps = b.reg.posiciones()
    assert len(ps) == 2 and all(D("7.5") < p.coste <= 8 for p in ps)
    assert b.reg.limite == 5


def test_nunca_mas_de_tres_posiciones_ni_de_la_mitad():
    b = bot(capital=1000, fraccion_por_operacion=D("0.1"))
    for _ in range(8):
        b.ciclo(True)
    assert len(b.reg.posiciones()) == 3
    b = bot(capital=1000, fraccion_por_operacion=D("0.5"))
    b.ciclo(True)
    assert D(490) < b.reg.posiciones()[0].coste <= 500
    with pytest.raises(ValueError):
        Ajustes(fraccion_por_operacion=D("0.51"))


def test_cierra_todo_al_perder_el_25_por_ciento_y_no_vuelve_a_comprar():
    b = bot(capital=100, tolera=100, stop_loss=D("0.5"))
    b.ciclo(True); b.ciclo(True)
    assert len(b.reg.posiciones()) == 2
    for p in b.reg.posiciones():
        b.datos.precios[p.simbolo] = libro(75)
    b.ciclo(False)
    assert len(b.reg.posiciones()) == 2 and not b.reg.detenido  # pierde un 20 %
    for p in b.reg.posiciones():
        b.datos.precios[p.simbolo] = libro(68)
    b.ciclo(True)
    assert b.reg.posiciones() == [] and "límite" in b.reg.detenido
    b.ciclo(True)
    assert b.reg.posiciones() == []


def test_limite_es_el_menor():
    assert limite_perdida(D(20), D(20)) == 5
    assert limite_perdida(D(20), D(2)) == 2


def test_no_se_cambian_limites_con_posiciones_abiertas():
    b = bot(); b.ciclo(True)
    with pytest.raises(ValueError):
        b.reg.nueva_ronda(D(1000), D(250))


# --- salidas ---
@pytest.mark.parametrize("precio,motivo", [(94, "stop-loss"), (110, "toma de beneficios")])
def test_salidas_y_no_repite_la_moneda(precio, motivo):
    b = bot(); b.ciclo(True)
    s = b.reg.posiciones()[0].simbolo
    b.datos.precios[s] = libro(precio)
    b.ciclo(False)
    assert b.reg.posiciones() == [] and b.reg.operaciones()[-1]["motivo"] == motivo
    assert abs(b.reg.efectivo - 20 - D(b.reg.operaciones()[-1]["ganancia"])) < D("1e-15")
    b.datos.precios.clear()
    b.ciclo(True)
    assert s not in [p.simbolo for p in b.reg.posiciones()]


def test_no_vende_sin_motivo():
    b = bot(); b.ciclo(True); b.ciclo(False)
    assert len(b.reg.posiciones()) == 1


def test_venta_parcial_se_reintenta():
    b = bot(capital=1000); b.ciclo(True)
    s = b.reg.posiciones()[0].simbolo
    b.datos.precios[s] = libro(90, q=2)
    b.ciclo(False)
    assert D("1.9") < b.reg.posiciones()[0].cantidad < 2
    b.ciclo(False)
    assert b.reg.posiciones() == []


def test_fallo_de_precio_bloquea_compras_sin_vender():
    b = bot(); b.ciclo(True)
    b.datos.precios[b.reg.posiciones()[0].simbolo] = OSError()
    b.ciclo(True)
    assert len(b.reg.posiciones()) == 1 and not b.reg.detenido


def test_importe_pequeno_o_redondeo_caro_no_compra():
    b = bot(capital=10); b.ciclo(True)
    assert b.reg.posiciones() == []
    b = bot()
    b.datos.ms = {"AAAUSDT": moneda("AAA", paso="0.01")}
    b.ciclo(True)
    assert b.reg.posiciones() == []


# --- órdenes sin respuesta clara ---
@pytest.mark.parametrize("entro", [True, False])
def test_orden_incierta_no_se_repite_y_se_consulta(entro):
    class Incierta(CuentaPapel):
        def comprar(self, *a): return Ejecucion("desconocida")
        def consultar(self, m, id):
            return Ejecucion("ok", D("0.08"), D(8), D("0.008")) if entro else Ejecucion("rechazada")
    b = bot(cuenta=Incierta)
    b.ciclo(True); b.ciclo(True)
    assert len(b.reg.pendientes()) == 1 and not b.reg.posiciones()
    b.reg.db.execute("UPDATE pendientes SET momento=0")
    b.ciclo(False)
    assert not b.reg.pendientes() and len(b.reg.posiciones()) == int(entro)


# --- análisis ---
def test_volumen_y_riesgos():
    v, r = AnalisisVolumen(None, Ajustes()), Resumen("AAAUSDT", D(10) ** 9, D(2), 10 ** 6)
    assert v.evaluar(velas(), r) == []
    assert v.evaluar(velas(compras="0.45"), r) and v.evaluar(velas(sube=False), r) and v.evaluar(velas(50), r)
    assert v.evaluar(velas()[:-1] + [Vela(D(110), D(10) ** 6, D(10) ** 6, 1)], r)
    d = Falsos(); e = EvaluacionRiesgos(d, Ajustes())
    assert e.problemas(moneda("AAA"), r) == []
    assert e.problemas(moneda("AAA"), Resumen("AAAUSDT", D(1), D(-20), 1))
    for malo in (Libro((), ()), libro(q=10), libro(1), Libro(((D(2), D(1)),), ((D(1), D(1)),))):
        assert e.libro(malo)
    d.velas = lambda s, i, n: velas(n - 1)
    assert e.problemas(moneda("AAA"), r)


def test_ignora_monedas_estables():
    assert "USDCUSDT" not in [m.simbolo for m, _ in bot().escaner.buscar()]


# --- protocolo, contra un servidor local que responde como la documentación ---
class Servidor(BaseHTTPRequestHandler):
    respuestas, vistas = {}, []

    def _r(self):
        ruta = self.path.split("?")[0]
        self.vistas.append((self.command, self.path, dict(self.headers)))
        estado, cuerpo = self.respuestas[self.command, ruta]
        self.send_response(estado); self.end_headers(); self.wfile.write(json.dumps(cuerpo).encode())
    do_GET = do_POST = _r
    def log_message(self, *a): pass


@pytest.fixture
def servidor(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1"); monkeypatch.setenv("no_proxy", "127.0.0.1")
    s = HTTPServer(("127.0.0.1", 0), Servidor)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    Servidor.vistas.clear()
    Servidor.respuestas = {("GET", "/api/v3/time"): (200, {"serverTime": 1499827319559})}
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def test_firma_del_ejemplo_oficial():
    import hashlib, hmac
    q = "symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1&recvWindow=5000&timestamp=1499827319559"
    k = "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j"
    assert hmac.new(k.encode(), q.encode(), hashlib.sha256).hexdigest() == \
        "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"


def orden(**k):
    return {"status": "FILLED", "side": "BUY", "executedQty": "0.080", "cummulativeQuoteQty": "8.0",
            "fills": [{"commission": "0.00008", "commissionAsset": "AAA"}], **k}


@pytest.mark.parametrize("respuesta,estado", [
    ((200, orden()), "ok"), ((200, orden(status="EXPIRED", executedQty="0", cummulativeQuoteQty="0", fills=[])), "rechazada"),
    ((200, orden(status="NEW")), "desconocida"), ((400, {"code": -2010, "msg": "saldo"}), "rechazada"),
    ((503, {"code": -1000, "msg": "x"}), "desconocida")])
def test_orden_testnet(servidor, respuesta, estado):
    Servidor.respuestas["POST", "/api/v3/order"] = respuesta
    c = CuentaTestnet(Cliente(servidor, "clave", "secreto"))
    e = c.comprar(moneda("AAA"), D("0.080"), D("100.20"), "id1")
    assert e.estado == estado
    _, ruta, cab = Servidor.vistas[-1]
    assert "timeInForce=FOK" in ruta and "newClientOrderId=id1" in ruta and "&signature=" in ruta
    assert {k.lower(): v for k, v in cab.items()}["x-mbx-apikey"] == "clave"
    if estado == "ok":
        assert (e.cantidad, e.dolares, e.comision) == (D("0.07992"), 8, D("0.008"))


def test_consulta_de_orden_inexistente(servidor):
    Servidor.respuestas["GET", "/api/v3/order"] = (400, {"code": -2013, "msg": "Order does not exist."})
    c = CuentaTestnet(Cliente(servidor, "k", "s"))
    assert c.consultar(moneda("AAA"), "id1").estado == "rechazada"


def test_lee_datos_publicos(servidor):
    Servidor.respuestas |= {
        ("GET", "/api/v3/exchangeInfo"): (200, {"symbols": [{
            "symbol": "AAAUSDT", "baseAsset": "AAA", "quoteAsset": "USDT", "status": "TRADING", "isSpotTradingAllowed": True,
            "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
                        {"filterType": "LOT_SIZE", "stepSize": "0.00100000", "minQty": "0.00100000"},
                        {"filterType": "NOTIONAL", "minNotional": "5.00000000"}]}]}),
        ("GET", "/api/v3/ticker/24hr"): (200, [{"symbol": "AAAUSDT", "quoteVolume": "9", "priceChangePercent": "1.5", "count": 3}]),
        ("GET", "/api/v3/klines"): (200, [[0, "1", "2", "3", "4", "5", 6, "7", 8, "9", "10", "0"]] * 3),
        ("GET", "/api/v3/depth"): (200, {"bids": [["4.0", "431"]], "asks": [["4.1", "12"]]})}
    d = Datos(Cliente(servidor))
    m = d.monedas()["AAAUSDT"]
    assert (m.paso, m.importe_minimo, m.activa) == (D("0.001"), 5, True)
    assert d.resumenes() == [Resumen("AAAUSDT", D(9), D("1.5"), 3)]
    assert d.velas("AAAUSDT", "1h", 2) == [Vela(D(4), D(7), D(10), 8)] * 2
    assert d.libro("AAAUSDT").ventas == ((D("4.1"), D(12)),)
