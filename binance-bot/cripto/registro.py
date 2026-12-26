"""Agente 8. Registro: anota cada compra y venta, y guarda el estado del bot."""

from __future__ import annotations

import csv
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal as D
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS estado (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS posiciones (simbolo TEXT PRIMARY KEY, cantidad TEXT NOT NULL,
  coste TEXT NOT NULL, valor TEXT NOT NULL, abierta REAL NOT NULL);
CREATE TABLE IF NOT EXISTS operaciones (id INTEGER PRIMARY KEY, momento REAL NOT NULL, lado TEXT NOT NULL,
  simbolo TEXT NOT NULL, cantidad TEXT NOT NULL, dolares TEXT NOT NULL, comision TEXT NOT NULL,
  ganancia TEXT, motivo TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pendientes (simbolo TEXT PRIMARY KEY, id TEXT NOT NULL, lado TEXT NOT NULL,
  motivo TEXT NOT NULL, momento REAL NOT NULL);
CREATE TABLE IF NOT EXISTS avisos (momento REAL NOT NULL, agente TEXT NOT NULL, texto TEXT NOT NULL);
"""


@dataclass(frozen=True)
class Posicion:
    simbolo: str
    cantidad: D
    coste: D
    valor: D


class Registro:
    def __init__(self, ruta: str | Path, silencioso: bool = False) -> None:
        self.db = sqlite3.connect(str(ruta), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(ESQUEMA)
        self.silencioso = silencioso

    @contextmanager
    def _transaccion(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def _leer(self, clave: str) -> str | None:
        f = self.db.execute("SELECT valor FROM estado WHERE clave=?", (clave,)).fetchone()
        return f["valor"] if f else None

    def _guardar(self, clave: str, valor: object) -> None:
        self.db.execute("INSERT OR REPLACE INTO estado VALUES (?,?)", (clave, str(valor)))

    configurado = property(lambda s: s._leer("capital") is not None)
    capital = property(lambda s: D(s._leer("capital") or "0"))
    limite = property(lambda s: D(s._leer("limite") or "0"))
    efectivo = property(lambda s: D(s._leer("efectivo") or "0"))
    detenido = property(lambda s: s._leer("detenido") or "")

    @property
    def patrimonio(self) -> D:
        return self.efectivo + sum((p.valor for p in self.posiciones()), D(0))

    def detener(self, motivo: str) -> None:
        self._guardar("detenido", motivo)

    def nueva_ronda(self, capital: D, limite: D) -> None:
        if self.posiciones() or self.pendientes():
            raise ValueError("Hay posiciones u órdenes sin cerrar: no se pueden cambiar los límites")
        with self._transaccion():
            for k, v in (("capital", capital), ("limite", limite), ("efectivo", capital), ("detenido", "")):
                self._guardar(k, v)

    def posiciones(self) -> list[Posicion]:
        return [Posicion(f["simbolo"], D(f["cantidad"]), D(f["coste"]), D(f["valor"]))
                for f in self.db.execute("SELECT * FROM posiciones ORDER BY abierta")]

    def valorar(self, simbolo: str, valor: D) -> None:
        self.db.execute("UPDATE posiciones SET valor=? WHERE simbolo=?", (str(valor), simbolo))

    def operada_hace_poco(self, simbolo: str, horas: int) -> bool:
        return self.db.execute("SELECT 1 FROM operaciones WHERE simbolo=? AND momento>? LIMIT 1",
                               (simbolo, time.time() - horas * 3600)).fetchone() is not None

    def pendientes(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM pendientes").fetchall()

    def abrir_pendiente(self, simbolo: str, id: str, lado: str, motivo: str) -> None:
        self.db.execute("INSERT INTO pendientes VALUES (?,?,?,?,?)", (simbolo, id, lado, motivo, time.time()))

    def cerrar_pendiente(self, simbolo: str) -> None:
        self.db.execute("DELETE FROM pendientes WHERE simbolo=?", (simbolo,))

    def anotar_compra(self, simbolo: str, cantidad: D, dolares: D, comision: D, motivo: str) -> None:
        with self._transaccion():
            self.db.execute("INSERT INTO posiciones VALUES (?,?,?,?,?)",
                            (simbolo, str(cantidad), str(dolares), str(dolares - comision), time.time()))
            self._operacion("COMPRA", simbolo, cantidad, dolares, comision, None, motivo)
            self._guardar("efectivo", self.efectivo - dolares)
            self.cerrar_pendiente(simbolo)
        self.avisar("Registro", f"COMPRA {simbolo}: {cantidad:.8f} por {dolares:.2f} $")

    def anotar_venta(self, p: Posicion, cantidad: D, dolares: D, comision: D, motivo: str, paso: D) -> None:
        resto = p.cantidad - cantidad
        ultima = resto < paso  # lo que no llega a un paso no se puede vender: cuenta como pérdida
        coste = p.coste if ultima else p.coste * cantidad / p.cantidad
        with self._transaccion():
            if ultima:
                self.db.execute("DELETE FROM posiciones WHERE simbolo=?", (p.simbolo,))
            else:
                self.db.execute("UPDATE posiciones SET cantidad=?, coste=?, valor=? WHERE simbolo=?",
                                (str(resto), str(p.coste - coste), str(p.valor * resto / p.cantidad), p.simbolo))
            self._operacion("VENTA", p.simbolo, cantidad, dolares, comision, dolares - coste, motivo)
            self._guardar("efectivo", self.efectivo + dolares)
            self.cerrar_pendiente(p.simbolo)
        self.avisar("Registro", f"VENTA {p.simbolo} ({motivo}): {dolares:.2f} $, resultado {dolares - coste:+.2f} $")

    def _operacion(self, lado, simbolo, cantidad, dolares, comision, ganancia, motivo) -> None:
        self.db.execute("INSERT INTO operaciones (momento,lado,simbolo,cantidad,dolares,comision,ganancia,motivo) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (time.time(), lado, simbolo, str(cantidad), str(dolares), str(comision),
                         None if ganancia is None else str(ganancia), motivo))

    def avisar(self, agente: str, texto: str) -> None:
        self.db.execute("INSERT INTO avisos VALUES (?,?,?)", (time.time(), agente, texto))
        if not self.silencioso:
            print(f"{time.strftime('%H:%M:%S')} [{agente}] {texto}", flush=True)

    def operaciones(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM operaciones ORDER BY id").fetchall()

    def exportar(self, ruta: Path) -> int:
        filas = self.operaciones()
        with ruta.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["fecha", "lado", "moneda", "cantidad", "dolares", "comision", "ganancia", "motivo"])
            for o in filas:
                w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(o["momento"])), o["lado"],
                            o["simbolo"], o["cantidad"], o["dolares"], o["comision"], o["ganancia"], o["motivo"]])
        return len(filas)
