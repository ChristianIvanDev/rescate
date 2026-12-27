"""Una base PostgreSQL de verdad, con su copia y su bitácora archivada, usando solo las herramientas de PostgreSQL."""

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import psycopg
import pytest

BIN = Path(os.environ.get("RESCATE_PG_BIN", "/usr/lib/postgresql/18/bin"))


def herramienta(nombre: str) -> str:
    return str(BIN / nombre)


def correr(*orden: str | Path) -> None:
    with open(os.devnull) as nada:
        subprocess.run(
            [str(o) for o in orden],
            check=True,
            stdin=nada,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


class Base:
    def __init__(self, datos: Path, archivo: Path, puerto: int):
        self.datos, self.archivo, self.puerto = datos, archivo, puerto
        self.dsn = f"host=127.0.0.1 port={puerto} user=postgres dbname=postgres"

    def arrancar(self) -> None:
        correr(
            herramienta("pg_ctl"),
            "-D",
            self.datos,
            "-l",
            self.datos.parent / f"{self.datos.name}.log",
            "-w",
            "start",
        )

    def parar(self, modo: str = "fast") -> None:
        correr(herramienta("pg_ctl"), "-D", self.datos, "-m", modo, "-w", "stop")

    def con(self) -> psycopg.Connection:
        return psycopg.connect(self.dsn, autocommit=True)

    def cerrar_segmento(self) -> None:
        """Pasa a otro segmento y espera a que el anterior quede archivado."""
        with self.con() as con:
            fila = con.execute("SELECT pg_walfile_name(pg_switch_wal())").fetchone()
            assert fila
            for _ in range(200):
                if (self.archivo / fila[0]).exists():
                    return
                time.sleep(0.05)
        raise TimeoutError("la bitácora no se archivó")


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Taller:
    """Crea la base, saca copias y las recupera en otra carpeta."""

    def __init__(self, carpeta: Path):
        self.carpeta = carpeta
        self.vivas: list[Base] = []
        archivo = carpeta / "archivo"
        archivo.mkdir()
        self.principal = Base(carpeta / "principal", archivo, puerto_libre())
        correr(
            herramienta("initdb"),
            "-D",
            self.principal.datos,
            "-U",
            "postgres",
            "-A",
            "trust",
            "-E",
            "UTF8",
            "--no-locale",
            "--no-sync",
        )
        copiar = f'copy "%p" "{archivo}\\%f"' if sys.platform == "win32" else f'cp "%p" "{archivo}/%f"'
        self._ajustar(
            self.principal, f"archive_mode = on\narchive_command = '{_comillas(copiar)}'\nwal_level = replica"
        )
        self._prender(self.principal)

    def _ajustar(self, base: Base, texto: str) -> None:
        with (base.datos / "postgresql.conf").open("a", encoding="utf-8") as f:
            f.write(
                f"\nport = {base.puerto}\nlisten_addresses = '127.0.0.1'\nunix_socket_directories = ''\n{texto}\n"
            )

    def _prender(self, base: Base) -> None:
        base.arrancar()
        self.vivas.append(base)

    def copiar(self) -> None:
        correr(
            herramienta("pg_basebackup"), "-h", "127.0.0.1", "-p", str(self.principal.puerto), "-U", "postgres",
            "-D", self.carpeta / "copia", "-X", "none", "-c", "fast", "--no-sync",
        )  # fmt: skip

    def recuperar(self, nombre: str, hasta: str = "") -> Base:
        base = Base(self.carpeta / nombre, self.principal.archivo, puerto_libre())
        shutil.copytree(self.carpeta / "copia", base.datos)
        a = base.archivo
        traer = f'copy "{a}\\%f" "%p"' if sys.platform == "win32" else f'cp "{a}/%f" "%p"'
        self._ajustar(
            base,
            f"archive_mode = off\nrestore_command = '{_comillas(traer)}'\nrecovery_target_action = promote\n{hasta}",
        )
        (base.datos / "recovery.signal").touch()
        self._prender(base)
        with base.con() as con:
            for _ in range(200):
                fila = con.execute("SELECT pg_is_in_recovery()").fetchone()
                if fila and not fila[0]:
                    return base
                time.sleep(0.05)
        raise TimeoutError("la base no terminó de recuperarse")

    def cerrar(self) -> None:
        for base in self.vivas:
            base.parar("immediate")


def _comillas(orden: str) -> str:
    return orden.replace("\\", "\\\\").replace("'", "''")


@pytest.fixture
def taller(tmp_path: Path):
    t = Taller(tmp_path)
    try:
        yield t
    finally:
        t.cerrar()
