"""Coordina a los agentes: primero se vigila lo abierto, después se busca algo nuevo."""

from __future__ import annotations

import time
from decimal import Decimal as D

from .agentes import (AnalisisVolumen, AsignacionPosiciones, Ejecutor, Escaner, EvaluacionRiesgos,
                      GuardianStopLoss, TomaBeneficios)
from .config import MAX_POSICIONES, Ajustes
from .modelos import comision
from .registro import Posicion, Registro


class Orquestador:
    def __init__(self, datos, cuenta, reg: Registro, aj: Ajustes | None = None, pausa=time.sleep) -> None:
        aj = aj or Ajustes()
        self.datos, self.cuenta, self.reg, self.aj, self.pausa = datos, cuenta, reg, aj, pausa
        self.escaner = Escaner(datos, aj)
        self.volumen = AnalisisVolumen(datos, aj)
        self.riesgos = EvaluacionRiesgos(datos, aj)
        self.asignacion = AsignacionPosiciones(reg, cuenta, aj)
        self.ejecutor = Ejecutor(datos, cuenta, reg)
        self.stop = GuardianStopLoss(reg, aj)
        self.beneficios = TomaBeneficios(aj)

    # --- vigilancia ---
    def _valor(self, p: Posicion) -> D:
        """Lo que se obtendría vendiendo ahora mismo, menos la comisión."""
        vendidas, ingreso = self.datos.libro(p.token).simular_venta(p.participaciones)
        if vendidas < p.participaciones:  # confirma antes de dar por perdido lo invendible
            self.pausa(2)
            vendidas, ingreso = self.datos.libro(p.token).simular_venta(p.participaciones)
        if vendidas == 0:
            return D(0)
        return ingreso - comision(vendidas, ingreso / vendidas, p.tasa, p.exponente)

    def _cobrar_si_resuelto(self, p: Posicion) -> bool:
        m = self.datos.mercado(p.mercado_id)
        if m is None or not m.cerrado or m.estado_resolucion not in ("resolved", "settled"):
            return False
        r = next(x for x in m.resultados if x.token == p.token)
        if r.precio is None:
            return False
        self.reg.anotar_venta(p, p.participaciones, p.participaciones * r.precio, D(0), "mercado resuelto")
        if r.precio > 0:
            self.reg.avisar("Registro", "Mercado ganado: comprueba en polymarket.com que el cobro esté reclamado")
        return True

    def valorar(self) -> bool:
        """Actualiza el valor de cada posición. False si alguna no se pudo comprobar."""
        todo_bien = True
        for p in self.reg.posiciones():
            if any(x["token"] == p.token for x in self.reg.pendientes()):
                todo_bien = False
                continue
            try:
                if self._cobrar_si_resuelto(p):
                    continue
                self.reg.valorar(p.token, self._valor(p))
            except Exception as e:
                todo_bien = False
                self.reg.avisar("Guardián", f"Sin precio para «{p.pregunta}» ({type(e).__name__}); se mantiene el último")
        return todo_bien

    def _vender(self, p: Posicion, motivo: str) -> None:
        try:
            self.ejecutor.vender(p, motivo)
        except Exception as e:  # una posición con fallo no debe impedir vender las demás
            self.reg.avisar("Ejecutor", f"No se pudo vender «{p.pregunta}» ({type(e).__name__}: {e}); se reintentará")

    def vigilar(self) -> bool:
        """Devuelve True si es seguro buscar compras nuevas."""
        self.ejecutor.conciliar()
        precios_ok = self.valorar()
        if not self.reg.detenido and self.stop.limite_total_superado():
            self.reg.detener("límite de pérdidas alcanzado")
            self.reg.avisar("Guardián", f"LÍMITE DE PÉRDIDAS: patrimonio {self.reg.patrimonio:.2f} $ de "
                                        f"{self.reg.capital:.2f} $. Se cierra todo y no se compra más.")
        if self.reg.detenido:
            for p in self.reg.posiciones():
                self._vender(p, "cierre total")
            return False
        for p in self.reg.posiciones():
            if self.stop.debe_vender(p):
                self._vender(p, "stop-loss")
            elif self.beneficios.debe_vender(p):
                self._vender(p, "toma de beneficios")
        return precios_ok and not self.reg.pendientes()

    # --- búsqueda ---
    def buscar(self) -> None:
        if self.reg.detenido or len(self.reg.posiciones()) >= MAX_POSICIONES:
            return
        if motivo := self.cuenta.puede_comprar():
            self.reg.avisar("Ejecutor", f"No se compra: {motivo}")
            return
        candidatos = self.escaner.buscar()
        self.reg.avisar("Escáner", f"{len(candidatos)} mercados nuevos")
        inicio = time.time()
        for m in candidatos:
            # No descuidar las posiciones abiertas mientras se analiza.
            if self.reg.posiciones() and time.time() - inicio > self.aj.pausa_vigilancia:
                return
            if self.reg.ya_operado(m.condicion):
                continue
            try:
                seguir = self._estudiar(m)
            except Exception as e:
                self.reg.avisar("Escáner", f"Se descarta «{m.pregunta}» por un error ({type(e).__name__}: {e})")
                seguir = not self.reg.pendientes()
            if not seguir:
                return

    def _estudiar(self, m) -> bool:
        v = self.volumen.analizar(m)
        if not v.fiable:
            self.reg.avisar("Volumen", f"Descartado: {v.motivo} · {m.pregunta}")
            return True
        problemas, libro = self.riesgos.evaluar(m, v.favorito)
        if problemas:
            self.reg.avisar("Riesgos", f"Descartado: {', '.join(problemas)} · {m.pregunta}")
            return True
        plan, motivo = self.asignacion.planificar(m, v.favorito, libro)
        if plan is None:
            self.reg.avisar("Asignación", f"Sin inversión: {motivo} · {m.pregunta}")
            return True
        # Una compra como mucho por búsqueda: después se vuelve a vigilar.
        return self.ejecutor.comprar(plan).estado == "rechazada"

    # --- bucle ---
    def ciclo(self, escanear: bool) -> None:
        if self.vigilar() and escanear:
            self.buscar()

    def ejecutar(self) -> None:
        ultimo = 0.0
        while not (self.reg.detenido and not self.reg.posiciones() and not self.reg.pendientes()):
            toca = time.time() - ultimo >= self.aj.pausa_escaneo
            try:
                self.ciclo(toca)
            except Exception as e:
                self.reg.avisar("Orquestador", f"Error, se reintenta: {type(e).__name__}: {e}")
            if toca:
                ultimo = time.time()
            self.pausa(self.aj.pausa_vigilancia)
        self.reg.avisar("Orquestador", f"Bot detenido: {self.reg.detenido}")
