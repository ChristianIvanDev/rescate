"""Un cliente que vende sin parar y anota, fuera de la base, cada venta que la base le confirmó.

La bitácora del testigo es la verdad del simulacro: si la base dijo "guardado" y después de recuperarla
no está, se perdió. Nada se estima.
"""

import json
import random
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import psycopg

ESTADOS = ("nuevo", "pagado", "enviado", "entregado")


def total_de(folio: int) -> int:
    """El total sale del folio, así se nota si alguien lo cambió."""
    return 10_000 + folio * 7919 % 490_000


@dataclass(frozen=True)
class Anotacion:
    folio: int
    version: int
    xid: int
    confirmada: float


class Testigo:
    __test__ = False  # Empieza con "Test" y pytest lo confunde con una prueba.

    def __init__(
        self, conexion: str, archivo: Path, clientes: int = 4, pausa: float = 0.02, primer_folio: int = 1
    ):
        self._conexion, self._archivo, self._pausa = conexion, archivo, pausa
        self._alto = threading.Event()
        self._candado = threading.Lock()
        self._salida = archivo.open("a", encoding="utf-8")
        self.rechazadas = 0
        self.dudosas = 0
        self._hilos = [
            threading.Thread(target=self._vender, args=(primer_folio + i, clientes), daemon=True)
            for i in range(clientes)
        ]

    def empezar(self) -> None:
        for h in self._hilos:
            h.start()

    def parar(self) -> None:
        self._alto.set()
        for h in self._hilos:
            h.join(timeout=30)
        self._salida.close()

    def _vender(self, folio: int, salto: int) -> None:
        azar = random.Random(folio)
        propios: list[
            tuple[int, int]
        ] = []  # Cada cliente solo toca sus pedidos: así el orden de cada uno es claro.
        con: psycopg.Connection | None = None
        while not self._alto.is_set():
            avanza = propios and azar.random() < 0.4
            lugar = azar.randrange(len(propios)) if avanza else -1
            en_commit = False
            try:
                if con is None or con.closed:
                    con = psycopg.connect(self._conexion, connect_timeout=2)
                if avanza:
                    cual, version = propios[lugar][0], propios[lugar][1] + 1
                    fila = con.execute(
                        "UPDATE pedidos SET version = %s, estado = %s, cambiado = clock_timestamp()"
                        " WHERE folio = %s RETURNING pg_current_xact_id()::text",
                        (version, ESTADOS[min(version, 4) - 1], cual),
                    ).fetchone()
                else:
                    cual, version = folio, 1
                    fila = con.execute(
                        "INSERT INTO pedidos (folio, cliente, total) VALUES (%s, %s, %s) RETURNING pg_current_xact_id()::text",
                        (cual, f"cliente {cual % 997}", total_de(cual)),
                    ).fetchone()
                en_commit = True
                con.commit()
                if fila is None:  # El pedido ya no está: alguien lo borró.
                    self.rechazadas += 1
                    propios.pop(lugar)
                else:
                    self._anotar(Anotacion(cual, version, int(fila[0]) % 2**32, time.time()))
                    if avanza:
                        propios[lugar] = (cual, version)
                    else:
                        propios.append((cual, version))
                        folio += salto
            except psycopg.Error:
                # Si se cortó mientras confirmaba, no se sabe si quedó: no cuenta ni a favor ni en contra.
                if en_commit:
                    self.dudosas += 1
                    if avanza:
                        propios.pop(lugar)
                    else:
                        folio += salto
                else:
                    self.rechazadas += 1
                if con is not None and not con.closed:
                    con.close()
                con = None
                self._alto.wait(0.2)
            self._alto.wait(self._pausa * azar.uniform(0.5, 1.5))
        if con is not None:
            con.close()

    def _anotar(self, a: Anotacion) -> None:
        with self._candado:
            self._salida.write(json.dumps(asdict(a)) + "\n")
            self._salida.flush()


def leer_bitacora(archivo: Path) -> list[Anotacion]:
    return [Anotacion(**json.loads(linea)) for linea in archivo.read_text(encoding="utf-8").splitlines()]
