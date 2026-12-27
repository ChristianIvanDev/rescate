"""Provoca un desastre de verdad en el laboratorio, recupera la base de varias formas y mide cada una."""

import json
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from importlib.resources import files
from pathlib import Path
from typing import Any

import psycopg

from rescate.buscar import Transaccion, leer_segmentos, sospechosas
from rescate.comparar import Cuenta, comparar
from rescate.devolver import Devuelto, devolver
from rescate.testigo import Anotacion, Testigo, leer_bitacora

DATOS = "/var/lib/postgresql/18/main"
SERVICIO = "postgresql@18-main"
PROGRAMAS = "/usr/lib/postgresql/18/bin"
SECRETOS = Path("infra/.secretos")
HISTORIA = 20_000  # Pedidos que ya existían antes de empezar, con folios aparte de los del testigo.
FOLIO_HISTORIA = 1_000_000_000


class Fallo(RuntimeError):
    """Algo del simulacro no salió como debía."""


def en(maquina: str, orden: str, usuario: str = "postgres") -> str:
    hecho = subprocess.run(
        ["docker", "exec", "-u", usuario, maquina, "bash", "-c", orden],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if hecho.returncode:
        raise Fallo(f"{maquina}: {orden}\n{hecho.stdout[-2000:]}{hecho.stderr[-2000:]}")
    return hecho.stdout


def consulta(maquina: str, texto: str) -> str:
    return en(maquina, f'psql -XAtqc "{texto}"').strip()


def entrada(maquina: str) -> str:
    puerto = {"base": 5441, "prueba": 5442}[maquina]
    clave = (SECRETOS / "clave_tienda").read_text(encoding="utf-8").split()[0]
    return f"host=127.0.0.1 port={puerto} dbname=tienda user=tienda password={clave} sslmode=require"


@dataclass
class Forma:
    nombre: str
    fases: dict[str, float] = field(default_factory=dict)
    cuenta: Cuenta | None = None
    devuelto: Devuelto | None = None
    revisada: bool = False
    """pg_amcheck recorrió tablas e índices de la base recuperada sin encontrar daños."""
    nota: str = ""

    @contextmanager
    def fase(self, nombre: str) -> Iterator[None]:
        inicio = time.monotonic()
        yield
        self.fases[nombre] = round(self.fases.get(nombre, 0) + time.monotonic() - inicio, 2)


@dataclass
class Simulacro:
    escenario: str
    relleno_mb: int
    carpeta: Path
    formas: list[Forma] = field(default_factory=list)
    datos: dict[str, Any] = field(default_factory=dict)

    # ---- Antes del desastre

    def preparar(self) -> None:
        with psycopg.connect(entrada("base")) as con:
            con.execute("DROP TABLE IF EXISTS pedidos, relleno")
            con.execute(files("rescate").joinpath("esquema.sql").read_text(encoding="utf-8"))
            con.execute(
                "INSERT INTO pedidos (folio, cliente, total)"
                " SELECT f, 'cliente ' || f %% 997, 10000 + f * 7919 %% 490000 FROM generate_series(%s::bigint, %s) f",
                (FOLIO_HISTORIA, FOLIO_HISTORIA + HISTORIA - 1),
            )
            con.execute("CREATE TABLE relleno (id bigint PRIMARY KEY, texto text NOT NULL)")
            con.execute("ALTER TABLE relleno ALTER texto SET STORAGE EXTERNAL")
            for parte in range(0, self.relleno_mb, 100):
                filas = min(100, self.relleno_mb - parte) * 1024
                con.execute(
                    "INSERT INTO relleno SELECT i, (SELECT string_agg(md5(i::text || j), '') FROM generate_series(1, 30) j)"
                    " FROM generate_series(%s::bigint, %s) i",
                    (parte * 1024, parte * 1024 + filas - 1),
                )
        self.cortar(
            900
        )  # Cargar datos produce bitácora más rápido de lo que se archiva: se espera a que alcance.
        self.datos["tamano_mb"] = round(
            int(consulta("base", "SELECT sum(pg_database_size(oid)) FROM pg_database")) / 2**20
        )

    def copiar(self) -> str:
        inicio = time.monotonic()
        en("bodega", "pgbackrest --stanza=principal --type=full backup")
        self.datos["copia_s"] = round(time.monotonic() - inicio, 2)
        ultima = self._copias()[-1]
        self.datos["copia_mb"] = round(ultima["info"]["repository"]["delta"] / 2**20, 1)
        return str(ultima["label"])

    def _copias(self) -> list[dict[str, Any]]:
        info = json.loads(en("bodega", "pgbackrest --stanza=principal info --output=json"))
        copias: list[dict[str, Any]] = info[0]["backup"]
        return copias

    def _testigo(self) -> Testigo:
        self._bitacora = self.carpeta / f"{self.escenario}.testigo.jsonl"
        self._bitacora.unlink(missing_ok=True)
        testigo = Testigo(entrada("base"), self._bitacora)
        testigo.empezar()
        return testigo

    # ---- Encontrar el daño

    def cortar(self, segundos: float = 60) -> str:
        """Cierra el segmento de bitácora en curso y espera a que llegue a la bodega."""
        segmento = consulta("base", "SELECT pg_walfile_name(pg_switch_wal())")
        self._esperar(
            lambda: (
                consulta(
                    "base",
                    f"SELECT coalesce(max(last_archived_wal), '') >= '{segmento}' FROM pg_stat_archiver",  # noqa: S608
                )
                == "t"
            ),
            segundos,
        )
        return segmento

    def buscar(self, forma: Forma, ultimo: str) -> tuple[list[Transaccion], Transaccion]:
        primero = self._copias()[0]["archive"]["start"]
        with forma.fase("encontrar el daño"):
            nombres = " ".join(_segmentos(primero, ultimo))
            en(
                "base",
                "rm -rf /tmp/bitacora && mkdir /tmp/bitacora && for s in "
                + nombres
                + "; do pgbackrest --stanza=principal archive-get $s /tmp/bitacora/$s; done",
            )
            programa = ["docker", "exec", "-e", "TZ=UTC", "-u", "postgres", "base", f"{PROGRAMAS}/pg_waldump"]
            todas = leer_segmentos(programa, "/tmp/bitacora", primero, ultimo)  # noqa: S108
            candidatas = sospechosas(todas, minimo=1000)
        if not candidatas:
            raise Fallo("no apareció ninguna transacción sospechosa")
        return todas, candidatas[0]

    # ---- Recuperar

    def recuperar(self, maquina: str, forma: Forma, opciones: str) -> None:
        with forma.fase("copiar archivos"):
            en(maquina, f"systemctl stop {SERVICIO} && find {DATOS} -mindepth 1 -delete", "root")
            en(maquina, f"pgbackrest --stanza=principal {opciones} restore")
        with forma.fase("repetir la bitácora"):
            en(maquina, f"systemctl start {SERVICIO}", "root")
            self._esperar(lambda: _responde(maquina) == "f", 900)

    def revisar(self, maquina: str, forma: Forma) -> None:
        en(maquina, f"{PROGRAMAS}/pg_amcheck -d tienda --install-missing --heapallindexed")
        forma.revisada = True

    def _esperar(self, listo: Callable[[], bool], segundos: float = 60) -> None:
        limite = time.monotonic() + segundos
        while not listo():
            if time.monotonic() > limite:
                raise Fallo("se acabó el tiempo de espera")
            time.sleep(0.1)

    def _contar(self, maquina: str, bitacora: list[Anotacion], antes: set[int]) -> Cuenta:
        with psycopg.connect(entrada(maquina)) as con:
            return comparar(con, bitacora, antes)

    # ---- Los desastres

    def error_humano(self, dano: str, segundos: float) -> None:
        """Alguien corre lo que no debía y la tienda sigue vendiendo hasta que se dan cuenta."""
        self.copiar()
        testigo = self._testigo()
        time.sleep(segundos)
        with psycopg.connect(entrada("base"), autocommit=True) as con:
            con.execute(dano.encode())
        time.sleep(segundos / 2)

        busqueda = Forma("busqueda")
        ultimo = self.cortar()
        al_decidir = leer_bitacora(self._bitacora)
        todas, mala = self.buscar(busqueda, ultimo)
        lugar = todas.index(mala)
        antes = {t.xid for t in todas[:lugar]}
        en_bitacora = {t.xid for t in todas}
        al_decidir = [a for a in al_decidir if a.xid in en_bitacora]
        self.datos["dano"] = {
            "orden": dano, "xid": mala.xid, "hora": mala.hora.isoformat(),
            "borradas": mala.borradas.total(), "cambiadas": mala.cambiadas.total(), "tablas_quitadas": bool(mala.archivos_quitados),
        }  # fmt: skip
        self._guardar_cinta(todas, mala, al_decidir)

        margen = Forma("con margen")
        self.recuperar("prueba", margen, _hasta_hora(mala.hora - timedelta(seconds=10)))
        margen.cuenta = self._contar("prueba", al_decidir, antes)
        self.revisar("prueba", margen)

        segundo = Forma("al segundo")
        self.recuperar("prueba", segundo, _hasta_hora(mala.hora.replace(microsecond=0)))
        segundo.cuenta = self._contar("prueba", al_decidir, antes)
        self.revisar("prueba", segundo)

        exacta = Forma("justo antes", dict(busqueda.fases))
        self.recuperar(
            "prueba", exacta, f"--type=xid --target={mala.xid} --target-exclusive --target-action=promote"
        )
        exacta.cuenta = self._contar("prueba", al_decidir, antes)
        self.revisar("prueba", exacta)

        # La tienda nunca cerró: el testigo sigue vendiendo mientras se devuelve lo dañado.
        lateral = Forma("solo lo dañado", dict(exacta.fases))
        with lateral.fase("devolver lo dañado"):
            if mala.archivos_quitados:
                self._devolver_tabla()
            else:
                with psycopg.connect(entrada("base")) as viva, psycopg.connect(entrada("prueba")) as sana:
                    lateral.devuelto = devolver(viva, sana, "pedidos", mala.xid, bool(mala.cambiadas))
        time.sleep(3)
        testigo.parar()
        completa = leer_bitacora(self._bitacora)
        lateral.cuenta = self._contar("base", completa, antes)
        self.revisar("base", lateral)
        self.datos["rechazadas"] = testigo.rechazadas
        self.formas = [margen, segundo, exacta, lateral]

        _exigir(exacta.cuenta.perdidas_antes == 0, "por transacción se perdió algo de antes del daño")
        _exigir(exacta.cuenta.danadas == 0, "por transacción quedó daño")
        _exigir(lateral.cuenta.perdidas == 0, "devolviendo lo dañado se perdió algo")
        revisar = lateral.devuelto.por_revisar if lateral.devuelto else 0
        _exigir(lateral.cuenta.danadas <= revisar, "quedó daño que nadie avisó")

    def _devolver_tabla(self) -> None:
        en("prueba", f"{PROGRAMAS}/pg_dump -d tienda -t pedidos -Fc -f /tmp/pedidos.dump")
        _pasar("prueba", "/tmp", "pedidos.dump", "base", "/tmp")  # noqa: S108
        en("base", f"{PROGRAMAS}/pg_restore -d tienda --single-transaction --exit-on-error /tmp/pedidos.dump")

    def sin_disco(self, segundos: float) -> None:
        """La máquina de la base pierde su disco de golpe."""
        self.copiar()
        testigo = self._testigo()
        time.sleep(segundos)
        en("base", f"systemctl kill -s KILL {SERVICIO}; find {DATOS} -mindepth 1 -delete", "root")
        testigo.parar()
        bitacora = leer_bitacora(self._bitacora)
        antes = {a.xid for a in bitacora}
        inicio = bitacora[0].confirmada
        self.datos["dudosas"] = testigo.dudosas
        self.datos["cinta"] = {
            "ventas_ms": [round((a.confirmada - inicio) * 1000) for a in bitacora],
            "dano_ms": round((bitacora[-1].confirmada - inicio) * 1000),
        }

        archivo = Forma("solo el archivo")
        self.recuperar("prueba", archivo, "--type=default")
        archivo.cuenta = self._contar("prueba", bitacora, antes)
        self.revisar("prueba", archivo)

        cinta = Forma("archivo y cinta")
        with cinta.fase("traer la cinta"):
            en("bodega", "systemctl stop rescate-cinta", "root")
            en("base", "rm -rf /var/lib/postgresql/cinta && mkdir /var/lib/postgresql/cinta")
            _pasar("bodega", "/var/lib/cinta", ".", "base", "/var/lib/postgresql/cinta")
            en("base", 'cd /var/lib/postgresql/cinta && for f in *.partial; do mv "$f" "${f%.partial}"; done')
        traer = 'pgbackrest --stanza=principal archive-get %f "%p" || cp /var/lib/postgresql/cinta/%f "%p"'
        self.recuperar("base", cinta, f"--type=default --recovery-option='restore_command={traer}'")
        cinta.cuenta = self._contar("base", bitacora, antes)
        self.revisar("base", cinta)
        # La ranura no viene en la copia: sin ella la cinta no puede seguir.
        consulta("base", "SELECT pg_create_physical_replication_slot('cinta', true)")
        en("bodega", "systemctl start rescate-cinta", "root")
        self.formas = [archivo, cinta]
        _exigir(cinta.cuenta.perdidas <= archivo.cuenta.perdidas, "la cinta no ayudó")
        _exigir(cinta.cuenta.segundos_perdidos < 2, "la cinta iba más de dos segundos atrás")

    def copia_danada(self, segundos: float) -> None:
        """La última copia se echó a perder en el disco y nadie se ha dado cuenta."""
        primera = self.copiar()
        testigo = self._testigo()
        time.sleep(segundos / 2)
        segunda = self.copiar()
        time.sleep(segundos / 2)
        en(
            "bodega",
            f"f=$(ls -S /var/lib/pgbackrest/backup/principal/{segunda}/bundle/* | head -1);"
            ' dd if=/dev/urandom of="$f" bs=64 count=1 seek=$(( $(stat -c %s "$f") / 128 )) conv=notrunc status=none',
        )
        testigo.parar()
        self.cortar()
        bitacora = leer_bitacora(self._bitacora)
        antes = {a.xid for a in bitacora}

        aviso = Forma("revisar las copias")
        with aviso.fase("revisar"):
            revision = subprocess.run(
                ["docker", "exec", "-u", "postgres", "bodega", "pgbackrest", "--stanza=principal", "--output=text", "verify"],
                capture_output=True, text=True, encoding="utf-8",
            )  # fmt: skip
        aviso.nota = (revision.stdout + revision.stderr).strip()[-600:]
        _exigir(
            "invalid" in aviso.nota or "error" in aviso.nota.lower(), "la revisión no notó la copia dañada"
        )

        ultima = Forma("la última copia")
        try:
            self.recuperar("prueba", ultima, "--type=default")
        except Fallo as e:
            ultima.nota = str(e).strip().splitlines()[-1][:300]
        _exigir(bool(ultima.nota), "una copia dañada se restauró como si nada")

        anterior = Forma("la copia anterior")
        self.recuperar("prueba", anterior, f"--type=default --set={primera}")
        anterior.cuenta = self._contar("prueba", bitacora, antes)
        self.revisar("prueba", anterior)
        self.formas = [aviso, ultima, anterior]
        _exigir(anterior.cuenta.perdidas == 0, "la copia anterior perdió ventas")

    # ---- Resultado

    def _guardar_cinta(self, todas: list[Transaccion], mala: Transaccion, bitacora: list[Anotacion]) -> None:
        """Cada venta confirmada, en el orden y con la hora de la bitácora de la base."""
        ventas = {a.xid for a in bitacora}
        horas = [(t.xid, t.hora) for t in todas if t.xid in ventas]
        inicio = horas[0][1]
        self.datos["cinta"] = {
            "inicio": inicio.isoformat(),
            "ventas_ms": [round((h - inicio).total_seconds() * 1000) for _, h in horas],
            "dano_ms": round((mala.hora - inicio).total_seconds() * 1000),
        }

    def guardar(self) -> Path:
        self.datos["versiones"] = {
            "postgresql": consulta("base", "SHOW server_version").split()[0],
            "pgbackrest": en("bodega", "pgbackrest version").split()[-1],
        }
        destino = self.carpeta / f"{self.escenario}.json"
        contenido = {
            "escenario": self.escenario,
            "fecha": datetime.now().astimezone().date().isoformat(),
            **self.datos,
            "formas": [
                asdict(f)
                | {"total_s": round(sum(f.fases.values()), 2)}
                | ({"conservadas": f.cuenta.conservadas} if f.cuenta else {})
                for f in self.formas
            ],
        }
        destino.write_text(json.dumps(contenido, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return destino


def _responde(maquina: str) -> str:
    try:
        return consulta(maquina, "SELECT pg_is_in_recovery()")
    except Fallo:
        return ""


def _hasta_hora(hora: datetime) -> str:
    return f"--type=time --target='{hora.strftime('%Y-%m-%d %H:%M:%S.%f')}+00' --target-action=promote"


def _segmentos(primero: str, ultimo: str) -> list[str]:
    """Los nombres seguidos entre dos segmentos de 16 MB de la misma línea de tiempo."""
    linea = primero[:8]
    a, b = (int(s[8:16], 16) * 256 + int(s[16:], 16) for s in (primero, ultimo))
    return [f"{linea}{n >> 8:08X}{n & 255:08X}" for n in range(a, b + 1)]


def _pasar(de: str, carpeta: str, que: str, a: str, destino: str) -> None:
    with subprocess.Popen(
        ["docker", "exec", "-u", "postgres", de, "tar", "-C", carpeta, "-cf", "-", que],
        stdout=subprocess.PIPE,
    ) as sale:
        subprocess.run(
            ["docker", "exec", "-i", "-u", "postgres", a, "tar", "-C", destino, "-xf", "-"],
            stdin=sale.stdout,
            check=True,
        )
    if sale.returncode:
        raise Fallo(f"no se pudo copiar {que} de {de} a {a}")


def _exigir(cierto: bool, reclamo: str) -> None:
    if not cierto:
        raise Fallo(reclamo)


ESCENARIOS: dict[str, Callable[[Simulacro, float], None]] = {
    "borrado": lambda s, t: s.error_humano("DELETE FROM pedidos", t),
    "precios": lambda s, t: s.error_humano("UPDATE pedidos SET total = 0", t),
    "tabla": lambda s, t: s.error_humano("DROP TABLE pedidos", t),
    "disco": lambda s, t: s.sin_disco(t * 2),
    "copia": lambda s, t: s.copia_danada(t),
}


def correr(escenario: str, relleno_mb: int, segundos: float, carpeta: Path) -> Simulacro:
    carpeta.mkdir(parents=True, exist_ok=True)
    s = Simulacro(escenario, relleno_mb, carpeta)
    s.preparar()
    try:
        ESCENARIOS[escenario](s, segundos)
    finally:
        s.guardar()
    return s
