"""rescate buscar | devolver | simulacro"""

import argparse
import io
import sys
from pathlib import Path

import psycopg

from rescate import buscar, simulacro
from rescate.devolver import devolver

CONDICIONES = (
    "Rescate se ofrece sin garantía. Los simulacros borran las bases del laboratorio a propósito, y «devolver»"
    " escribe en tu base. Pruébalo antes en una copia. Para aceptar, agrega --acepto."
)


def principal(argumentos: list[str] | None = None) -> int:
    for salida in (sys.stdout, sys.stderr):
        if isinstance(salida, io.TextIOWrapper):
            salida.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(
        prog="rescate", description="Recupera PostgreSQL al punto exacto y mide cuánto se perdió."
    )
    comun = argparse.ArgumentParser(add_help=False)
    comun.add_argument("--acepto", action="store_true", help="acepto las condiciones de uso")
    ordenes = p.add_subparsers(dest="orden", required=True)

    b = ordenes.add_parser("buscar", parents=[comun], help="qué transacción hizo el daño")
    b.add_argument("carpeta", type=Path, help="carpeta con segmentos de bitácora (WAL)")
    b.add_argument("--minimo", type=int, default=100, help="filas borradas o cambiadas para sospechar")
    b.add_argument("--pg-waldump", default="pg_waldump")

    d = ordenes.add_parser(
        "devolver", parents=[comun], help="regresa a la base viva solo lo que dañó una transacción"
    )
    d.add_argument("tabla")
    d.add_argument("--xid", type=int, required=True)
    d.add_argument(
        "--viva", required=True, help="conexión a la base en uso (usa ~/.pgpass para la contraseña)"
    )
    d.add_argument("--sana", required=True, help="conexión a la base recuperada hasta justo antes")
    d.add_argument(
        "--cambio-filas", action="store_true", help="la transacción cambió filas, no solo las borró"
    )

    s = ordenes.add_parser(
        "simulacro", parents=[comun], help="provoca un desastre en el laboratorio y mide la recuperación"
    )
    s.add_argument("escenario", choices=simulacro.ESCENARIOS)
    s.add_argument("--relleno-mb", type=int, default=100)
    s.add_argument("--segundos", type=float, default=24)
    s.add_argument("--resultados", type=Path, default=Path("resultados"))

    a = p.parse_args(argumentos)
    if not a.acepto:
        print(CONDICIONES, file=sys.stderr)
        return 2
    try:
        if a.orden == "buscar":
            _buscar(a)
        elif a.orden == "devolver":
            _devolver(a)
        else:
            _simulacro(a)
    except (ValueError, RuntimeError, OSError, psycopg.Error) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


def _buscar(a: argparse.Namespace) -> None:
    lista = buscar.sospechosas(buscar.transacciones(a.carpeta, a.pg_waldump), a.minimo)
    if not lista:
        print(f"Ninguna transacción borró o cambió {a.minimo} filas ni quitó tablas.")
    for t in lista:
        print(f"Transacción {t.xid}, confirmada {t.hora:%Y-%m-%d %H:%M:%S.%f} UTC")
        for tabla in sorted(t.borradas.keys() | t.cambiadas.keys()):
            print(f"  tabla {tabla}: {t.borradas[tabla]:,} borradas, {t.cambiadas[tabla]:,} cambiadas")
        if t.archivos_quitados:
            print(f"  quitó o rehízo: {', '.join(map(str, t.archivos_quitados))}")
        print(
            f"  para volver a justo antes: pgbackrest --type=xid --target={t.xid} --target-exclusive restore"
        )


def _devolver(a: argparse.Namespace) -> None:
    with psycopg.connect(a.viva) as viva, psycopg.connect(a.sana) as sana:
        r = devolver(viva, sana, a.tabla, a.xid, a.cambio_filas)
    print(f"{r.repuestas:,} filas repuestas, {r.corregidas:,} corregidas y {r.por_revisar:,} por revisar.")


def _simulacro(a: argparse.Namespace) -> None:
    s = simulacro.correr(a.escenario, a.relleno_mb, a.segundos, a.resultados)
    print(f"{a.escenario}: base de {s.datos['tamano_mb']:,} MB")
    for f in s.formas:
        c = f.cuenta
        perdida = (
            f"perdió {c.perdidas:,} de {c.confirmadas:,} (de antes: {c.perdidas_antes:,}), {c.danadas:,} dañadas"
            if c
            else f.nota
        )
        print(f"  {f.nombre}: {sum(f.fases.values()):.1f} s; {perdida}")
        print("    " + ", ".join(f"{k} {v:.1f} s" for k, v in f.fases.items()))


if __name__ == "__main__":
    sys.exit(principal())
