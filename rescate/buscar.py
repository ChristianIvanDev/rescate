"""Busca en la bitácora de PostgreSQL (WAL) la transacción que hizo el daño."""

import os
import re
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

# rmgr: Heap  len (rec/tot): 54/54, tx: 739, lsn: 0/0152F3C8, prev 0/0152F390, desc: DELETE ..., blkref #0: rel 1663/5/16385 blk 0
_LINEA = re.compile(r"^rmgr: (\w+)\s.*?tx:\s*(\d+), lsn: (\S+), prev \S+, desc: (\w+)(.*)$")
_TABLA = re.compile(r"blkref #0: rel \d+/(\d+)/(\d+)")
_HORA = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?)")
_ARCHIVOS = re.compile(r"; rels: ([^;]+)")
_HIJAS = re.compile(r"; subxacts: ([\d ]+)")
_SEGMENTO = re.compile(r"^[0-9A-F]{24}$")
_PRIMERA_PROPIA = 16384  # PostgreSQL reserva los números de abajo para sus catálogos.
_OPERACION = {"DELETE": "borradas", "UPDATE": "cambiadas", "HOT_UPDATE": "cambiadas", "INSERT": "agregadas"}


@dataclass
class Transaccion:
    """Lo que hizo una transacción confirmada. Las tablas van por el número de su archivo en disco."""

    xid: int
    hora: datetime
    lsn: str
    borradas: Counter[int] = field(default_factory=Counter)
    cambiadas: Counter[int] = field(default_factory=Counter)
    agregadas: Counter[int] = field(default_factory=Counter)
    archivos_quitados: tuple[int, ...] = ()

    @property
    def filas(self) -> int:
        return self.borradas.total() + self.cambiadas.total()


def leer(lineas: Iterable[str]) -> Iterator[Transaccion]:
    """Convierte la salida de pg_waldump en transacciones confirmadas, en el orden en que se confirmaron."""
    abiertas: dict[int, dict[str, Counter[int]]] = {}
    for linea in lineas:
        partes = _LINEA.match(linea)
        if not partes:
            continue
        gestor, xid, lsn, operacion, resto = partes[1], int(partes[2]), partes[3], partes[4], partes[5]
        if gestor == "Heap":
            campo, tabla = _OPERACION.get(operacion), _TABLA.search(resto)
            if campo is None or tabla is None or int(tabla[2]) < _PRIMERA_PROPIA:
                continue
            cuentas = abiertas.setdefault(
                xid, {"borradas": Counter(), "cambiadas": Counter(), "agregadas": Counter()}
            )
            cuentas[campo][int(tabla[2])] += 1
        elif gestor == "Transaction" and operacion in ("COMMIT", "ABORT"):
            hijas = _HIJAS.search(resto)
            propias = [xid, *(int(x) for x in hijas[1].split())] if hijas else [xid]
            cuentas_todas = [c for x in propias if (c := abiertas.pop(x, None))]
            hora = _HORA.search(resto)
            if operacion == "ABORT" or not hora:
                continue
            t = Transaccion(xid, datetime.fromisoformat(hora[1]).replace(tzinfo=UTC), lsn)
            for c in cuentas_todas:
                t.borradas += c["borradas"]
                t.cambiadas += c["cambiadas"]
                t.agregadas += c["agregadas"]
            if quitados := _ARCHIVOS.search(resto):
                t.archivos_quitados = tuple(
                    n for r in quitados[1].split() if (n := int(r.rsplit("/", 1)[1])) >= _PRIMERA_PROPIA
                )
            yield t


def transacciones(carpeta: Path, pg_waldump: str = "pg_waldump") -> list[Transaccion]:
    """Lee todos los segmentos de una carpeta. Deben ser seguidos y de la misma línea de tiempo."""
    segmentos = sorted(p.name for p in carpeta.iterdir() if _SEGMENTO.match(p.name))
    if not segmentos:
        raise ValueError(f"No hay segmentos de bitácora en {carpeta}")
    if len({s[:8] for s in segmentos}) > 1:
        raise ValueError("Hay segmentos de varias líneas de tiempo: deja solo los de la que quieres revisar")
    return leer_segmentos([pg_waldump], str(carpeta), segmentos[0], segmentos[-1])


def leer_segmentos(programa: list[str], carpeta: str, primero: str, ultimo: str) -> list[Transaccion]:
    """`programa` es cómo se llama a pg_waldump; puede entrar antes a otra máquina."""
    orden = [*programa, "-p", carpeta, "-r", "Heap", "-r", "Transaction", primero, ultimo]
    entorno = {**os.environ, "TZ": "UTC"}
    with (
        tempfile.TemporaryFile("w+", encoding="utf-8") as errores,
        subprocess.Popen(
            orden, stdout=subprocess.PIPE, stderr=errores, text=True, encoding="utf-8", env=entorno
        ) as proceso,
    ):
        assert proceso.stdout
        lista = list(leer(proceso.stdout))
        proceso.wait()
        errores.seek(0)
        error = errores.read().strip()
    # El último segmento casi nunca termina en un registro completo; eso es normal. Un hueco en medio no lo es.
    if proceso.returncode and not _es_el_final(error, ultimo):
        raise RuntimeError(f"pg_waldump no pudo leer la bitácora: {error}")
    return lista


def _es_el_final(error: str, ultimo: str) -> bool:
    """Dice si pg_waldump se detuvo en el último segmento o justo después de él."""
    if hallado := re.search(r"at ([0-9A-F]+)/([0-9A-F]+)", error):
        segmento = f"{int(hallado[1], 16):08X}{int(hallado[2], 16) >> 24:08X}"
        return segmento >= ultimo[8:]
    if hallado := re.search(r"([0-9A-F]{24})", error):
        return hallado[1] > ultimo
    return False


def sospechosas(lista: Iterable[Transaccion], minimo: int = 100) -> list[Transaccion]:
    """Las que borraron o cambiaron muchas filas, o quitaron tablas; la más grande primero."""
    elegidas = [t for t in lista if t.filas >= minimo or t.archivos_quitados]
    return sorted(elegidas, key=lambda t: (bool(t.archivos_quitados), t.filas), reverse=True)
