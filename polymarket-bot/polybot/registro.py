"""Agente 8. Registro: anota cada compra y venta, y guarda el estado del bot."""

from __future__ import annotations

import csv
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal as D
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS estado (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS posiciones (
  token TEXT PRIMARY KEY, condicion TEXT NOT NULL, mercado_id TEXT NOT NULL,
  pregunta TEXT NOT NULL, resultado TEXT NOT NULL, eventos TEXT NOT NULL,
  participaciones TEXT NOT NULL, coste TEXT NOT NULL, valor TEXT NOT NULL,
  tasa TEXT NOT NULL, exponente TEXT NOT NULL, abierta REAL NOT NULL);
CREATE TABLE IF NOT EXISTS operaciones (
  id INTEGER PRIMARY KEY, momento REAL NOT NULL, lado TEXT NOT NULL, token TEXT NOT NULL,
  condicion TEXT NOT NULL, pregunta TEXT NOT NULL, resultado TEXT NOT NULL,
  participaciones TEXT NOT NULL, dolares TEXT NOT NULL, comision TEXT NOT NULL,
  ganancia TEXT, motivo TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pendientes (
  token TEXT PRIMARY KEY, lado TEXT NOT NULL, antes TEXT NOT NULL, dolares TEXT NOT NULL,
  precio TEXT NOT NULL, motivo TEXT NOT NULL, momento REAL NOT NULL,
  condicion TEXT NOT NULL, mercado_id TEXT NOT NULL, pregunta TEXT NOT NULL,
  resultado TEXT NOT NULL, eventos TEXT NOT NULL, tasa TEXT NOT NULL, exponente TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS avisos (momento REAL NOT NULL, agente TEXT NOT NULL, texto TEXT NOT NULL);
"""
POLVO = D("0.01")  # el exchange no admite vender menos de 0,01 participaciones


@dataclass(frozen=True)
class Posicion:
    token: str
    condicion: str
    mercado_id: str
    pregunta: str
    resultado: str
    eventos: tuple[str, ...]
    participaciones: D
    coste: D
    valor: D
    tasa: D
    exponente: D
    abierta: float


class Registro:
    def __init__(self, ruta: str | Path, silencioso: bool = False) -> None:
        self.db = sqlite3.connect(str(ruta), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(ESQUEMA)
        self.silencioso = silencioso

    # --- estado general ---
    def leer(self, clave: str) -> str | None:
        fila = self.db.execute("SELECT valor FROM estado WHERE clave=?", (clave,)).fetchone()
        return fila["valor"] if fila else None

    def guardar(self, clave: str, valor: object) -> None:
        self.db.execute("INSERT OR REPLACE INTO estado VALUES (?,?)", (clave, str(valor)))

    @property
    def configurado(self) -> bool:
        return self.leer("capital") is not None

    @property
    def capital(self) -> D:
        return D(self.leer("capital") or "0")

    @property
    def limite(self) -> D:
        return D(self.leer("limite") or "0")

    @property
    def efectivo(self) -> D:
        return D(self.leer("efectivo") or "0")

    @property
    def detenido(self) -> str:
        return self.leer("detenido") or ""

    def detener(self, motivo: str) -> None:
        self.guardar("detenido", motivo)

    @property
    def patrimonio(self) -> D:
        return self.efectivo + sum((p.valor for p in self.posiciones()), D(0))

    def nueva_ronda(self, capital: D, limite: D) -> None:
        if self.posiciones() or self.pendientes():
            raise ValueError("Hay posiciones u órdenes sin cerrar: no se pueden cambiar los límites")
        self.db.execute("BEGIN IMMEDIATE")
        for clave, valor in (("capital", capital), ("limite", limite), ("efectivo", capital),
                             ("detenido", ""), ("ronda", time.time())):
            self.guardar(clave, valor)
        self.db.execute("COMMIT")

    # --- posiciones ---
    def posiciones(self) -> list[Posicion]:
        filas = self.db.execute("SELECT * FROM posiciones ORDER BY abierta").fetchall()
        return [Posicion(f["token"], f["condicion"], f["mercado_id"], f["pregunta"], f["resultado"],
                         tuple(filter(None, f["eventos"].split(","))), D(f["participaciones"]),
                         D(f["coste"]), D(f["valor"]), D(f["tasa"]), D(f["exponente"]), f["abierta"])
                for f in filas]

    def valorar(self, token: str, valor: D) -> None:
        self.db.execute("UPDATE posiciones SET valor=? WHERE token=?", (str(valor), token))

    def ya_operado(self, condicion: str) -> bool:
        return self.db.execute("SELECT 1 FROM operaciones WHERE condicion=? LIMIT 1",
                               (condicion,)).fetchone() is not None

    # --- órdenes enviadas cuyo resultado aún no se conoce ---
    def pendientes(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM pendientes").fetchall()

    def abrir_pendiente(self, **campos: object) -> None:
        campos["momento"] = time.time()
        nombres = ",".join(campos)
        marcas = ",".join("?" * len(campos))
        self.db.execute(f"INSERT INTO pendientes ({nombres}) VALUES ({marcas})",
                        [v if isinstance(v, float) else str(v) for v in campos.values()])

    def cerrar_pendiente(self, token: str) -> None:
        self.db.execute("DELETE FROM pendientes WHERE token=?", (token,))

    # --- compras y ventas: cada una es una sola transacción ---
    def anotar_compra(self, p: sqlite3.Row, partes: D, dolares: D, comision: D) -> None:
        coste = dolares + comision
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("INSERT INTO posiciones VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
                p["token"], p["condicion"], p["mercado_id"], p["pregunta"], p["resultado"],
                p["eventos"], str(partes), str(coste), str(dolares), p["tasa"], p["exponente"],
                time.time()))
            self._operacion("COMPRA", p, partes, dolares, comision, None, p["motivo"])
            self.guardar("efectivo", self.efectivo - coste)
            self.cerrar_pendiente(p["token"])
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.avisar("Registro", f"COMPRA {partes:.2f} de «{p['resultado']}» por {coste:.2f} $ · {p['pregunta']}")

    def anotar_venta(self, pos: Posicion, partes: D, dolares: D, comision: D, motivo: str) -> None:
        partes = min(partes, pos.participaciones)
        resto = pos.participaciones - partes
        ultima = resto < POLVO
        coste = pos.coste if ultima else pos.coste * partes / pos.participaciones
        neto = dolares - comision
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if ultima:
                self.db.execute("DELETE FROM posiciones WHERE token=?", (pos.token,))
            else:
                self.db.execute("UPDATE posiciones SET participaciones=?, coste=?, valor=? WHERE token=?", (
                    str(resto), str(pos.coste - coste), str(pos.valor * resto / pos.participaciones), pos.token))
            self._operacion("VENTA", {"token": pos.token, "condicion": pos.condicion,
                                      "pregunta": pos.pregunta, "resultado": pos.resultado},
                            partes, dolares, comision, neto - coste, motivo)
            self.guardar("efectivo", self.efectivo + neto)
            self.cerrar_pendiente(pos.token)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.avisar("Registro", f"VENTA ({motivo}) {partes:.2f} de «{pos.resultado}» por {neto:.2f} $, "
                                f"resultado {neto - coste:+.2f} $ · {pos.pregunta}")

    def _operacion(self, lado, p, partes, dolares, comision, ganancia, motivo) -> None:
        self.db.execute(
            "INSERT INTO operaciones (momento,lado,token,condicion,pregunta,resultado,participaciones,"
            "dolares,comision,ganancia,motivo) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (time.time(), lado, p["token"], p["condicion"], p["pregunta"], p["resultado"], str(partes),
             str(dolares), str(comision), None if ganancia is None else str(ganancia), motivo))

    # --- avisos y exportación ---
    def avisar(self, agente: str, texto: str) -> None:
        self.db.execute("INSERT INTO avisos VALUES (?,?,?)", (time.time(), agente, texto))
        if not self.silencioso:
            print(f"{time.strftime('%H:%M:%S')} [{agente}] {texto}", flush=True)

    def operaciones(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM operaciones ORDER BY id").fetchall()

    def exportar(self, ruta: Path) -> int:
        filas = self.operaciones()
        with ruta.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["fecha", "lado", "pregunta", "resultado", "participaciones", "dolares",
                        "comision_estimada", "ganancia", "motivo"])
            for o in filas:
                # Las preguntas las escriben terceros: evita que Excel las lea como fórmula.
                texto = [("'" + s if s[:1] in "=+-@" else s) for s in (o["pregunta"], o["resultado"])]
                w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(o["momento"])), o["lado"],
                            *texto, o["participaciones"], o["dolares"], o["comision"], o["ganancia"], o["motivo"]])
        return len(filas)
