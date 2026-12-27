"""Regresa a la base viva solo lo que dañó una transacción, sin tocar lo que pasó después.

Necesita otra base recuperada hasta justo antes del daño.
"""

from dataclasses import dataclass

import psycopg
from psycopg import sql


@dataclass(frozen=True)
class Devuelto:
    repuestas: int
    """Filas que faltaban y se volvieron a meter."""
    corregidas: int
    """Filas cambiadas por la transacción dañina que recuperaron sus valores."""
    por_revisar: int
    """Filas distintas que alguien tocó después del daño. No se cambian: quedan en la tabla `<tabla>_por_revisar_<xid>`."""


def devolver(
    viva: psycopg.Connection, sana: psycopg.Connection, tabla: str, xid: int, cambio_filas: bool
) -> Devuelto:
    """Todo ocurre en una transacción de `viva`: queda completo o no queda nada. Quien llama confirma."""
    esquema, _, nombre = tabla.rpartition(".")
    cual = sql.Identifier(esquema or "public", nombre)
    columnas, llave = _columnas(sana, tabla)
    if not llave:
        raise ValueError(f"{tabla} no tiene llave primaria: no hay forma segura de emparejar sus filas")
    if _columnas(viva, tabla) != (columnas, llave):
        raise ValueError(f"{tabla} ya no tiene las mismas columnas en las dos bases")
    lista = sql.SQL(", ").join(map(sql.Identifier, columnas))
    unir = sql.SQL(", ").join(map(sql.Identifier, llave))
    de = {"tabla": cual, "lista": lista, "llave": unir}

    viva.execute(sql.SQL("LOCK TABLE {tabla} IN SHARE ROW EXCLUSIVE MODE").format(**de))
    viva.execute(
        sql.SQL("CREATE TEMP TABLE sana ON COMMIT DROP AS SELECT {lista} FROM {tabla} WITH NO DATA").format(
            **de
        )
    )
    with (
        sana.cursor().copy(
            sql.SQL("COPY (SELECT {lista} FROM {tabla}) TO STDOUT (FORMAT binary)").format(**de)
        ) as sale,
        viva.cursor().copy(sql.SQL("COPY sana ({lista}) FROM STDIN (FORMAT binary)").format(**de)) as entra,
    ):
        for trozo in sale:
            entra.write(trozo)
    viva.execute(sql.SQL("ALTER TABLE sana ADD PRIMARY KEY ({llave})").format(**de))
    viva.execute("ANALYZE sana")

    corregidas = por_revisar = 0
    if cambio_filas:
        distintas = sql.SQL("({v}) IS DISTINCT FROM ({s})").format(
            v=_con("v", columnas), s=_con("s", columnas)
        )
        resto = [c for c in columnas if c not in llave]
        if resto:
            corregidas = viva.execute(
                sql.SQL(
                    "UPDATE {tabla} v SET {cambios} FROM sana s WHERE {misma} AND v.xmin::text = %s AND {distintas}"
                ).format(
                    **de,
                    cambios=sql.SQL(", ").join(
                        sql.SQL("{0} = s.{0}").format(sql.Identifier(c)) for c in resto
                    ),
                    misma=_misma(llave),
                    distintas=distintas,
                ),
                (str(xid),),
            ).rowcount
        # Lleva el número de la transacción: repetir el rescate no pisa lo que ya se estaba revisando.
        revisar = f"{nombre}_por_revisar_{xid}"
        diferencias = sql.SQL(
            "SELECT to_jsonb(s) AS antes_del_dano, to_jsonb(v) AS ahora FROM {tabla} v JOIN sana s ON {misma} WHERE {distintas}"
        ).format(**de, misma=_misma(llave), distintas=distintas)
        por_revisar = viva.execute(diferencias).rowcount
        if por_revisar:
            destino = sql.Identifier(esquema or "public", revisar)
            viva.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} AS ").format(destino) + diferencias)
    repuestas = viva.execute(
        sql.SQL(
            "INSERT INTO {tabla} ({lista}) OVERRIDING SYSTEM VALUE"
            " SELECT {lista} FROM sana s WHERE NOT EXISTS (SELECT FROM {tabla} v WHERE {misma})"
        ).format(**de, misma=_misma(llave))
    ).rowcount
    return Devuelto(repuestas, corregidas, por_revisar)


def _con(alias: str, columnas: list[str]) -> sql.Composed:
    return sql.SQL(", ").join(sql.Identifier(alias, c) for c in columnas)


def _misma(llave: list[str]) -> sql.Composed:
    return sql.SQL("({}) = ({})").format(_con("v", llave), _con("s", llave))


def _columnas(con: psycopg.Connection, tabla: str) -> tuple[list[str], list[str]]:
    """Las columnas que se pueden escribir y las de la llave primaria."""
    filas = con.execute(
        """SELECT a.attname, coalesce(a.attnum = ANY (i.indkey), false)
           FROM pg_attribute a LEFT JOIN pg_index i ON i.indrelid = a.attrelid AND i.indisprimary
           WHERE a.attrelid = %s::regclass AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
           ORDER BY a.attnum""",
        (tabla,),
    ).fetchall()
    return [f[0] for f in filas], [f[0] for f in filas if f[1]]
