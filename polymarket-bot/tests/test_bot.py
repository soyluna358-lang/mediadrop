from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from polymarket import errors as err
from polymarket.models.clob.order_book import OrderBook
from polymarket.models.clob.order_response import AcceptedOrder, RejectedOrder
from polymarket.models.gamma.market import Market

from polybot.agentes import AnalisisVolumen, EvaluacionRiesgos
from polybot.bolsa import CuentaReal, CuentaSimulada, convertir_libro, convertir_mercado
from polybot.config import Ajustes, limite_perdida
from polybot.modelos import Ejecucion, Libro, Mercado, Nivel, Operacion, Resultado
from polybot.orquestador import Orquestador
from polybot.registro import Registro

REGLAS = ("This market will resolve to Yes if the event happens before the end date. Otherwise it resolves "
          "to No. The resolution source is the official website.")


def libro(compra="0.49", venta="0.50", q="10000"):
    niveles = lambda p: (Nivel(D(p), D(q)),) if p else ()
    return Libro(niveles(compra), niveles(venta), D("0.01"), D(5))


def mercado(i=1, **k):
    base = dict(id=str(i), condicion=f"c{i}", pregunta=f"¿Pregunta {i}?", descripcion=REGLAS, fuente="",
                eventos=(f"e{i}",), resultados=(Resultado(f"si{i}", "Yes"), Resultado(f"no{i}", "No")),
                cierre=datetime.now(UTC) + timedelta(days=20), cerrado=False, acepta_ordenes=True,
                estado_resolucion=None, volumen_24h=D(10000))
    return Mercado(**{**base, **k})


def flujo(i=1, n=40, lado="BUY", token="si"):
    return [Operacion(f"w{j}", f"{token}{i}", lado, D(500), D("0.5"), datetime.now(UTC)) for j in range(n)]


class DatosFalsos:
    def __init__(self, n=5):
        self.ms = {str(i): mercado(i) for i in range(1, n + 1)}
        self.libros = {}
        self.aclaraciones = False

    def mercados_nuevos(self, *a): return list(self.ms.values())
    def mercado(self, id): return self.ms[id]
    def operaciones(self, condicion, desde): return flujo(int(condicion[1:]))
    def tiene_aclaraciones(self, id): return self.aclaraciones

    def libro(self, token):
        b = self.libros.get(token) or (libro() if token.startswith("si") else libro("0.50", "0.51"))
        if isinstance(b, Exception):
            raise b
        return b


def bot(capital=1000, tolera=250, aj=None, datos=None, cuenta=None):
    datos = datos or DatosFalsos()
    reg = Registro(":memory:", silencioso=True)
    reg.nueva_ronda(D(capital), limite_perdida(D(capital), D(tolera)))
    aj = aj or Ajustes(fraccion_por_operacion=D("0.08"))
    return Orquestador(datos, cuenta or CuentaSimulada(datos), reg, aj, pausa=lambda s: None)


# --- límites pedidos por el usuario ---
def test_nunca_mas_de_tres_posiciones():
    b = bot()
    for _ in range(8):
        b.ciclo(True)
    assert len(b.reg.posiciones()) == 3


def test_nunca_mas_de_la_mitad_en_un_mercado_aunque_se_configure_el_maximo():
    b = bot(aj=Ajustes(fraccion_por_operacion=D("0.5"), reserva_de_seguridad=False))
    b.ciclo(True)
    assert D(490) < b.reg.posiciones()[0].coste <= D(500)
    with pytest.raises(ValueError):
        Ajustes(fraccion_por_operacion=D("0.51"))


def test_cierra_todo_al_perder_el_25_por_ciento_y_no_vuelve_a_comprar():
    b = bot(aj=Ajustes(fraccion_por_operacion=D("0.4"), reserva_de_seguridad=False, stop_loss=D("0.99")))
    b.ciclo(True); b.ciclo(True)
    assert len(b.reg.posiciones()) == 2
    for i in (1, 2):
        b.datos.libros[f"si{i}"] = libro("0.33", "0.34")
    b.ciclo(True)
    assert b.reg.posiciones() == [] and "límite" in b.reg.detenido
    b.ciclo(True)
    assert b.reg.posiciones() == []


def test_no_cierra_todo_justo_antes_del_limite():
    b = bot(aj=Ajustes(fraccion_por_operacion=D("0.4"), reserva_de_seguridad=False, stop_loss=D("0.99")))
    b.ciclo(True)
    b.datos.libros["si1"] = libro("0.20", "0.21")  # pierde un 24 %
    b.ciclo(False)
    assert len(b.reg.posiciones()) == 1 and not b.reg.detenido


def test_la_reserva_respeta_el_limite_aunque_todo_valga_cero():
    b = bot(tolera=100, aj=Ajustes(fraccion_por_operacion=D("0.5")))
    for _ in range(5):
        b.ciclo(True)
    assert b.reg.posiciones() and b.reg.efectivo >= D(900)


def test_con_20_dolares_y_ajustes_por_defecto_abre_una_posicion_de_5():
    b = bot(capital=20, tolera=20, aj=Ajustes())
    for _ in range(4):
        b.ciclo(True)
    p, = b.reg.posiciones()
    assert b.reg.limite == 5 and p.coste == 5 and b.reg.efectivo == 15


def test_limite_es_el_menor_entre_lo_tolerado_y_el_25():
    assert limite_perdida(D(100), D(10)) == 10
    assert limite_perdida(D(100), D(90)) == 25
    with pytest.raises(ValueError):
        limite_perdida(D(100), D(0))


def test_no_se_cambian_limites_con_posiciones_abiertas():
    b = bot(); b.ciclo(True)
    with pytest.raises(ValueError):
        b.reg.nueva_ronda(D(5000), D(1000))


# --- salidas ---
@pytest.mark.parametrize("precio,motivo", [("0.38", "stop-loss"), ("0.65", "toma de beneficios")])
def test_salidas(precio, motivo):
    b = bot(); b.ciclo(True)
    b.datos.libros["si1"] = libro(precio, str(D(precio) + D("0.01")))
    b.ciclo(False)
    assert b.reg.posiciones() == [] and b.reg.operaciones()[-1]["motivo"] == motivo
    ganancia = D(b.reg.operaciones()[-1]["ganancia"])
    assert (ganancia > 0) == (motivo != "stop-loss")
    assert abs(b.reg.efectivo - 1000 - ganancia) < D("1e-15")


def test_venta_parcial_se_reintenta():
    b = bot(); b.ciclo(True)
    b.datos.libros["si1"] = libro("0.30", "0.31", q="100")
    b.ciclo(False)
    p, = b.reg.posiciones()
    assert p.participaciones == D(60)
    b.ciclo(False)
    assert b.reg.posiciones() == []


def test_un_precio_que_falla_bloquea_compras_y_no_dispara_ventas():
    b = bot(); b.ciclo(True)
    b.datos.libros["si1"] = ConnectionError()
    b.ciclo(True)
    assert len(b.reg.posiciones()) == 1 and not b.reg.detenido


def test_un_fallo_al_vender_no_impide_cerrar_las_demas():
    b = bot(); b.ciclo(True); b.ciclo(True)
    b.reg.detener("prueba")
    b.datos.libros["si1"] = ConnectionError()
    b.ciclo(False)
    assert [p.token for p in b.reg.posiciones()] == ["si1"]


def test_mercado_resuelto_se_cobra():
    b = bot(); b.ciclo(True)
    b.datos.ms["1"] = mercado(1, cerrado=True, estado_resolucion="resolved",
                              resultados=(Resultado("si1", "Yes", D(1)), Resultado("no1", "No", D(0))))
    b.ciclo(False)
    assert b.reg.posiciones() == [] and b.reg.efectivo == 1080


# --- órdenes sin respuesta clara ---
class CuentaIncierta(CuentaSimulada):
    def __init__(self, datos, entro):
        super().__init__(datos)
        self.entro, self.partes = entro, D(0)

    def participaciones(self, token): return self.partes

    def comprar(self, token, dolares, gasto, precio):
        if self.entro:
            self.partes = dolares / D("0.5")
        return Ejecucion("desconocida", detalle="corte de red")


@pytest.mark.parametrize("entro", [True, False])
def test_orden_incierta_no_se_repite_y_se_concilia(entro):
    datos = DatosFalsos()
    b = bot(datos=datos, cuenta=CuentaIncierta(datos, entro))
    b.ciclo(True); b.ciclo(True)
    assert len(b.reg.pendientes()) == 1 and b.reg.posiciones() == []
    b.reg.db.execute("UPDATE pendientes SET momento = momento - 700")
    b.ciclo(False)
    assert b.reg.pendientes() == [] and len(b.reg.posiciones()) == int(entro)


# --- volumen y riesgos ---
def test_volumen():
    a, m = AnalisisVolumen(None, Ajustes()), mercado()
    v = a.evaluar(m, flujo())
    assert v.fiable and v.favorito.token == "si1"
    assert a.evaluar(m, flujo(token="no")).favorito.token == "no1"
    assert a.evaluar(m, flujo(lado="SELL")).favorito.token == "no1"
    assert "circular" in a.evaluar(m, flujo() + flujo(lado="SELL")).motivo or not a.evaluar(m, flujo() + flujo(lado="SELL")).fiable
    assert not a.evaluar(m, flujo(n=10)).fiable
    ballena = [Operacion("w0", "si1", "BUY", D(50000), D("0.5"), datetime.now(UTC))]
    assert "una billetera" in a.evaluar(m, flujo() + ballena).motivo


@pytest.mark.parametrize("cambio", [
    dict(descripcion="Corta"), dict(descripcion=REGLAS + " Resolved at our sole discretion."),
    dict(estado_resolucion="disputed"), dict(cierre=None),
    dict(cierre=datetime.now(UTC) + timedelta(hours=3)), dict(acepta_ordenes=False)])
def test_riesgos_del_mercado(cambio):
    m = mercado(**cambio)
    assert EvaluacionRiesgos(DatosFalsos(), Ajustes()).evaluar(m, m.resultados[0])[0]


@pytest.mark.parametrize("malo", [libro(None), libro("0.50", "0.50"), libro("0.40", "0.50"),
                                  libro("0.93", "0.94"), libro(q="100"), libro("0.29", "0.30")])
def test_riesgos_del_libro(malo):
    d, m = DatosFalsos(), mercado()
    r = EvaluacionRiesgos(d, Ajustes())
    assert r.evaluar(m, m.resultados[0])[0] == []
    d.libros["si1"] = malo
    assert r.evaluar(m, m.resultados[0])[0]
    d.libros.clear(); d.aclaraciones = True
    assert r.evaluar(m, m.resultados[0])[0]


# --- conexión con el SDK oficial ---
def test_convierte_modelos_del_sdk():
    b = OrderBook.model_validate({
        "market": "0x" + "1" * 64, "asset_id": "123", "timestamp": "1700000000000", "hash": "h",
        "bids": [{"price": "0.40", "size": "5"}, {"price": "0.48", "size": "7"}],
        "asks": [{"price": "0.60", "size": "5"}, {"price": "0.50", "size": "9"}],
        "min_order_size": "5", "tick_size": "0.01", "neg_risk": False, "last_trade_price": "0.49"})
    l = convertir_libro(b)
    assert (l.mejor_compra, l.mejor_venta) == (D("0.48"), D("0.50"))
    m = convertir_mercado(Market.model_validate({
        "id": "9", "conditionId": "0x" + "1" * 64, "question": "Q", "description": REGLAS,
        "outcomes": '["Yes","No"]', "outcomePrices": '["0.5","0.5"]', "clobTokenIds": '["123","456"]',
        "acceptingOrders": True, "enableOrderBook": True, "closed": False, "volume24hr": 12,
        "endDate": "2030-01-01T00:00:00Z", "umaResolutionStatus": "disputed", "feesEnabled": True,
        "feeSchedule": {"exponent": 1, "rate": 0.05, "takerOnly": True, "rebateRate": 0},
        "events": [{"id": 7}]}))
    assert m.resultados[0].token == "123" and m.estado_resolucion == "disputed" and m.eventos == ("7",)
    assert m.comision(D(100), D("0.5")) == D("1.25")


class ClienteFalso:
    def __init__(self, r): self.r, self.orden = r, None
    def get_closed_only_mode(self): return False
    def place_market_order(self, **k):
        self.orden = k
        if isinstance(self.r, Exception):
            raise self.r
        return self.r


def aceptada(estado, hace, toma):
    return AcceptedOrder(order_id="o", status=estado, making_amount=D(hace), taking_amount=D(toma),
                         trade_ids=(), transactions_hashes=())


@pytest.mark.parametrize("respuesta,estado", [
    (aceptada("matched", 5, 10), "ok"), (aceptada("delayed", 0, 0), "desconocida"),
    (RejectedOrder(code="fok_not_filled", message="x"), "rechazada"),
    (err.TransportError("corte"), "desconocida"), (err.UserInputError("mal"), "rechazada"),
    (err.RequestRejectedError("x", status=400), "rechazada"),
    (err.RequestRejectedError("x", status=502), "desconocida")])
def test_respuestas_del_exchange(respuesta, estado):
    c = ClienteFalso(respuesta)
    e = CuentaReal(c, lambda: {"blocked": False}).comprar("1", D("5.009"), D("5.1"), D("0.51"))
    assert e.estado == estado and c.orden["amount"] == D("5.00") and c.orden["order_type"] == "FOK"
    if estado == "ok":
        assert (e.participaciones, e.dolares) == (10, 5)


def test_region_bloqueada_o_sin_comprobar_no_compra():
    def falla(): raise OSError
    assert CuentaReal(ClienteFalso(None), lambda: {"blocked": True, "country": "XX"}).puede_comprar()
    assert CuentaReal(ClienteFalso(None), falla).puede_comprar()
    assert CuentaReal(ClienteFalso(None), dict).puede_comprar()
    assert CuentaReal(ClienteFalso(None), lambda: {"blocked": False}).puede_comprar() == ""
