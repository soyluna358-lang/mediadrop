"""Coordina a los agentes: primero se vigila lo abierto, después se busca algo nuevo."""

from __future__ import annotations

import time
from decimal import Decimal as D

from .agentes import (AnalisisVolumen, AsignacionPosiciones, Ejecutor, Escaner, EvaluacionRiesgos,
                      GuardianStopLoss, TomaBeneficios)
from .config import COMISION, MAX_POSICIONES, Ajustes
from .registro import Posicion, Registro


class Orquestador:
    """`datos` (precios reales) sirve para analizar; `cuenta` para valorar y operar."""

    def __init__(self, datos, cuenta, reg: Registro, aj: Ajustes | None = None, pausa=time.sleep) -> None:
        aj = aj or Ajustes()
        self.datos, self.cuenta, self.reg, self.aj, self.pausa = datos, cuenta, reg, aj, pausa
        self.escaner = Escaner(datos, aj)
        self.volumen = AnalisisVolumen(datos, aj)
        self.riesgos = EvaluacionRiesgos(datos, aj)
        self.asignacion = AsignacionPosiciones(reg, cuenta, aj)
        self.ejecutor = Ejecutor(cuenta, reg)
        self.stop = GuardianStopLoss(reg, aj)
        self.beneficios = TomaBeneficios(aj)

    def _valor(self, p: Posicion) -> D:
        """Lo que se obtendría vendiendo ahora mismo, menos la comisión."""
        cantidad = self.cuenta.monedas()[p.simbolo].cantidad(p.cantidad)
        hecho, cobrado = self.cuenta.libro(p.simbolo).vender(cantidad)
        if hecho < cantidad:  # confirma antes de dar por perdido lo invendible
            self.pausa(2)
            hecho, cobrado = self.cuenta.libro(p.simbolo).vender(cantidad)
        return cobrado * (1 - COMISION)

    def _valorar(self) -> bool:
        bien = True
        for p in self.reg.posiciones():
            try:
                self.reg.valorar(p.simbolo, self._valor(p))
            except Exception as e:
                bien = False
                self.reg.avisar("Guardián", f"{p.simbolo}: sin precio ({type(e).__name__}: {e}); se mantiene el último")
        return bien

    def _vender(self, p: Posicion, motivo: str) -> None:
        try:
            self.ejecutor.vender(p, motivo)
        except Exception as e:  # una posición con fallo no debe impedir vender las demás
            self.reg.avisar("Ejecutor", f"{p.simbolo}: no se pudo vender ({type(e).__name__}: {e}); se reintentará")

    def vigilar(self) -> bool:
        """Devuelve True si es seguro buscar compras nuevas."""
        self.ejecutor.conciliar()
        precios_ok = self._valorar()
        if not self.reg.detenido and self.stop.limite_total_superado():
            self.reg.detener("límite de pérdidas alcanzado")
            self.reg.avisar("Guardián", f"LÍMITE DE PÉRDIDAS: quedan {self.reg.patrimonio:.2f} $ de "
                                        f"{self.reg.capital:.2f} $. Se cierra todo y no se compra más.")
        for p in self.reg.posiciones():
            if self.reg.detenido:
                self._vender(p, "cierre total")
            elif self.stop.debe_vender(p):
                self._vender(p, "stop-loss")
            elif self.beneficios.debe_vender(p):
                self._vender(p, "toma de beneficios")
        return precios_ok and not self.reg.detenido and not self.reg.pendientes()

    def buscar(self) -> None:
        if len(self.reg.posiciones()) >= MAX_POSICIONES:
            return
        candidatos = self.escaner.buscar()
        self.reg.avisar("Escáner", f"{len(candidatos)} monedas con volumen suficiente")
        inicio = time.time()
        for m, r in candidatos:
            # No descuidar las posiciones abiertas mientras se analiza.
            if self.reg.posiciones() and time.time() - inicio > self.aj.pausa_vigilancia:
                return
            for nombre, agente in (("Volumen", self.volumen), ("Riesgos", self.riesgos)):
                if mal := agente.problemas(m, r):
                    self.reg.avisar(nombre, f"{m.simbolo} descartada: {', '.join(mal)}")
                    break
            else:
                plan, motivo = self.asignacion.planificar(m.simbolo)
                if plan is None:
                    self.reg.avisar("Asignación", f"{m.simbolo} sin inversión: {motivo}")
                elif self.ejecutor.comprar(plan).estado != "rechazada":
                    return  # una compra por búsqueda: después se vuelve a vigilar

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
