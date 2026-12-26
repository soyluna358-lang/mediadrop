"""Datos que se pasan los agentes. Precios y dinero siempre en Decimal."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D


@dataclass(frozen=True)
class Resultado:
    """Un resultado comprable de un mercado (Sí, No, Equipo A...)."""

    token: str
    nombre: str
    precio: D | None = None


@dataclass(frozen=True)
class Mercado:
    id: str
    condicion: str
    pregunta: str
    descripcion: str
    fuente: str
    eventos: tuple[str, ...]
    resultados: tuple[Resultado, Resultado]
    cierre: datetime | None
    cerrado: bool
    acepta_ordenes: bool
    estado_resolucion: str | None
    volumen_24h: D
    tasa_comision: D = D(0)
    exponente_comision: D = D(1)

    def comision(self, participaciones: D, precio: D) -> D:
        return comision(participaciones, precio, self.tasa_comision, self.exponente_comision)


def comision(participaciones: D, precio: D, tasa: D, exponente: D) -> D:
    """Misma fórmula que usa el SDK oficial para estimar la comisión."""
    if tasa == 0 or not 0 < precio < 1:
        return D(0)
    return participaciones * tasa * (precio * (1 - precio)) ** exponente


@dataclass(frozen=True)
class Nivel:
    precio: D
    cantidad: D


@dataclass(frozen=True)
class Libro:
    """Libro de órdenes con el mejor precio primero en ambos lados."""

    compras: tuple[Nivel, ...]
    ventas: tuple[Nivel, ...]
    tick: D
    minimo: D
    ultimo: D | None = None

    @property
    def mejor_compra(self) -> D | None:
        return self.compras[0].precio if self.compras else None

    @property
    def mejor_venta(self) -> D | None:
        return self.ventas[0].precio if self.ventas else None

    def simular_compra(self, dolares: D, precio_max: D) -> tuple[D, D]:
        """(participaciones, coste) de gastar `dolares` sin pasar de precio_max."""
        partes, gastado = D(0), D(0)
        for n in self.ventas:
            if n.precio > precio_max or gastado >= dolares:
                break
            q = min(n.cantidad, (dolares - gastado) / n.precio)
            partes, gastado = partes + q, gastado + q * n.precio
        return partes, gastado

    def simular_venta(self, cantidad: D, precio_min: D = D(0)) -> tuple[D, D]:
        """(vendidas, ingreso) de vender `cantidad` sin bajar de precio_min."""
        vendidas, ingreso = D(0), D(0)
        for n in self.compras:
            if n.precio < precio_min or vendidas >= cantidad:
                break
            q = min(n.cantidad, cantidad - vendidas)
            vendidas, ingreso = vendidas + q, ingreso + q * n.precio
        return vendidas, ingreso

    def profundidad(self, lado: str, margen: D = D("0.05")) -> D:
        """Dólares disponibles a menos de `margen` del mejor precio."""
        niveles = self.compras if lado == "compras" else self.ventas
        if not niveles:
            return D(0)
        mejor = niveles[0].precio
        return sum((n.precio * n.cantidad for n in niveles if abs(n.precio - mejor) <= margen), D(0))


@dataclass(frozen=True)
class Operacion:
    """Una operación pública de cualquier participante."""

    billetera: str
    token: str
    lado: str
    cantidad: D
    precio: D
    momento: datetime

    @property
    def dolares(self) -> D:
        return self.cantidad * self.precio


@dataclass(frozen=True)
class Ejecucion:
    """Respuesta a una orden. `desconocida` = pudo ejecutarse; hay que comprobarlo."""

    estado: str  # "ok" | "rechazada" | "desconocida"
    participaciones: D = D(0)
    dolares: D = D(0)
    detalle: str = ""


@dataclass(frozen=True)
class Plan:
    mercado: Mercado
    resultado: Resultado
    libro: Libro
    gasto_maximo: D  # comisión incluida
    precio_maximo: D
