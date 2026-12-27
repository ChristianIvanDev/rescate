"""Compara la base recuperada con lo que el testigo tenía confirmado."""

from collections.abc import Collection
from dataclasses import dataclass

import psycopg

from rescate.testigo import Anotacion, total_de


@dataclass(frozen=True)
class Cuenta:
    confirmadas: int
    """Ventas y cambios que la base confirmó."""
    perdidas: int
    """Confirmadas que ya no están."""
    perdidas_antes: int
    """De las perdidas, las que se habían confirmado antes del daño."""
    segundos_perdidos: float
    """Entre la primera y la última confirmada que se perdió."""
    danadas: int
    """Pedidos que siguen ahí con un total que no es el suyo."""

    @property
    def conservadas(self) -> int:
        return self.confirmadas - self.perdidas


def comparar(
    con: psycopg.Connection, bitacora: Collection[Anotacion], antes_del_dano: Collection[int]
) -> Cuenta:
    """`antes_del_dano` son los números de transacción que se confirmaron antes que la dañina."""
    existe = con.execute("SELECT to_regclass('pedidos')").fetchone()
    filas = (
        con.execute("SELECT folio, version, total FROM pedidos").fetchall() if existe and existe[0] else []
    )
    versiones = {folio: version for folio, version, _ in filas}
    faltan = [a for a in bitacora if versiones.get(a.folio, 0) < a.version]
    antes = set(antes_del_dano)
    horas = [a.confirmada for a in faltan]
    return Cuenta(
        confirmadas=len(bitacora),
        perdidas=len(faltan),
        perdidas_antes=sum(a.xid in antes for a in faltan),
        segundos_perdidos=round(max(horas) - min(horas), 3) if horas else 0.0,
        danadas=sum(total != total_de(folio) for folio, _, total in filas),
    )
