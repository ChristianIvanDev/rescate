import time
from datetime import timedelta
from importlib.resources import files
from pathlib import Path

import psycopg
import pytest
from conftest import Base, Taller, herramienta

from rescate.buscar import Transaccion, sospechosas, transacciones
from rescate.comparar import comparar
from rescate.devolver import devolver
from rescate.testigo import Anotacion, Testigo, leer_bitacora, total_de

ESQUEMA = files("rescate").joinpath("esquema.sql").read_text(encoding="utf-8")


def poner_pedidos(con: psycopg.Connection, cuantos: int, desde: int = 1_000_000) -> None:
    con.execute(
        "INSERT INTO pedidos (folio, cliente, total) SELECT f, 'cliente', 10000 + f * 7919 %% 490000 FROM generate_series(%s::bigint, %s) f",
        (desde, desde + cuantos - 1),
    )


def leer_wal(base: Base) -> list[Transaccion]:
    base.cerrar_segmento()
    return transacciones(base.archivo, herramienta("pg_waldump"))


def numero(con: psycopg.Connection, tabla: str) -> int:
    fila = con.execute("SELECT relfilenode FROM pg_class WHERE oid = %s::regclass", (tabla,)).fetchone()
    assert fila
    return int(fila[0])


def test_encuentra_quien_hizo_el_dano(taller: Taller) -> None:
    base = taller.principal
    with base.con() as con:
        con.execute(ESQUEMA)
        poner_pedidos(con, 5000)
        pedidos = numero(con, "pedidos")
        con.execute("CREATE TABLE otra AS SELECT 1 AS x")
        otra = numero(con, "otra")
        with con.transaction(force_rollback=True):
            con.execute("DELETE FROM pedidos")  # Se arrepintió: no debe aparecer.
        con.execute("UPDATE pedidos SET estado = 'pagado' WHERE folio = 1000001")
        con.execute("UPDATE pedidos SET total = 0 WHERE folio < 1003000")
        with (
            con.transaction(),
            con.transaction(),
        ):  # La de adentro es un punto de guardado, con número propio.
            con.execute("DELETE FROM pedidos WHERE folio >= 1004000")
        con.execute("DROP TABLE otra")
    todas = leer_wal(base)
    quito, cambio, borro = sospechosas(todas)
    assert otra in quito.archivos_quitados
    assert (cambio.cambiadas[pedidos], cambio.borradas[pedidos]) == (3000, 0)
    assert (borro.cambiadas[pedidos], borro.borradas[pedidos]) == (0, 1000)
    assert [t.xid for t in todas if t.cambiadas[pedidos] == 1]


@pytest.mark.parametrize("falla", ["falta un segmento", "un segmento dañado"])
def test_una_bitacora_incompleta_se_rechaza(taller: Taller, falla: str) -> None:
    base = taller.principal
    with base.con() as con:
        con.execute(ESQUEMA)
    for i in range(3):
        with base.con() as con:
            poner_pedidos(con, 100, desde=1000 * (i + 1))
        base.cerrar_segmento()
    segmentos = sorted(p for p in base.archivo.iterdir() if len(p.name) == 24)
    if falla == "falta un segmento":
        segmentos[-2].unlink()
    else:
        with segmentos[-2].open("r+b") as f:
            f.seek(400)
            f.write(b"\xff" * 2000)
    with pytest.raises(RuntimeError):
        transacciones(base.archivo, herramienta("pg_waldump"))


def vender_y_danar(
    taller: Taller, carpeta: Path, dano: str
) -> tuple[list[Anotacion], list[Transaccion], Transaccion]:
    base = taller.principal
    with base.con() as con:
        con.execute(ESQUEMA)
        poner_pedidos(con, 2000)
    taller.copiar()
    testigo = Testigo(base.dsn, carpeta / "testigo.jsonl", pausa=0.004)
    testigo.empezar()
    time.sleep(1.5)
    with base.con() as con:
        con.execute(dano)
    time.sleep(1.5)
    testigo.parar()
    todas = leer_wal(base)
    return leer_bitacora(carpeta / "testigo.jsonl"), todas, sospechosas(todas)[0]


def test_por_transaccion_no_pierde_nada_de_antes(taller: Taller, tmp_path: Path) -> None:
    bitacora, todas, dano = vender_y_danar(taller, tmp_path, "UPDATE pedidos SET total = 0")
    antes = [t.xid for t in todas[: todas.index(dano)]]
    despues = {t.xid for t in todas[todas.index(dano) :]}
    exacta = taller.recuperar(
        "exacta", f"recovery_target_xid = '{dano.xid}'\nrecovery_target_inclusive = off"
    )
    with exacta.con() as con:
        cuenta = comparar(con, bitacora, antes)
    assert (cuenta.perdidas_antes, cuenta.danadas) == (0, 0)
    assert cuenta.perdidas == sum(a.xid in despues for a in bitacora) > 0

    # A una hora: se pierde exactamente lo confirmado después de ella, ni más ni menos.
    hora = dano.hora - timedelta(seconds=0.5)
    por_hora = taller.recuperar("por_hora", f"recovery_target_time = '{hora.isoformat()}'")
    quedan = {t.xid for t in todas if t.hora <= hora}
    with por_hora.con() as con:
        cuenta = comparar(con, bitacora, antes)
    assert cuenta.danadas == 0
    assert cuenta.perdidas == sum(a.xid not in quedan for a in bitacora)
    assert cuenta.perdidas_antes == sum(a.xid in antes and a.xid not in quedan for a in bitacora) > 0


@pytest.mark.parametrize(
    "dano", ["DELETE FROM pedidos WHERE folio % 3 = 0", "UPDATE pedidos SET total = 0 WHERE folio >= 1000000"]
)
def test_devolver_solo_lo_danado_conserva_todo(taller: Taller, tmp_path: Path, dano: str) -> None:
    bitacora, todas, mala = vender_y_danar(taller, tmp_path, dano)
    sana = taller.recuperar("sana", f"recovery_target_xid = '{mala.xid}'\nrecovery_target_inclusive = off")
    with taller.principal.con() as con, sana.con() as buena:
        assert comparar(con, bitacora, []).danadas or comparar(con, bitacora, []).perdidas
        with con.transaction():
            hecho = devolver(con, buena, "pedidos", mala.xid, bool(mala.cambiadas))
        cuenta = comparar(con, bitacora, [])
        assert (cuenta.perdidas, cuenta.danadas) == (0, 0)
        assert hecho.repuestas == mala.borradas.total()
        assert hecho.corregidas == mala.cambiadas.total()
        with con.transaction():  # Repetirlo no hace nada.
            otra_vez = devolver(con, buena, "pedidos", mala.xid, bool(mala.cambiadas))
        assert (otra_vez.repuestas, otra_vez.corregidas) == (0, 0)


def test_lo_que_alguien_toco_despues_se_deja_para_revisar(taller: Taller) -> None:
    base = taller.principal
    with base.con() as con:
        con.execute(ESQUEMA)
        poner_pedidos(con, 500)
        taller.copiar()
        con.execute("UPDATE pedidos SET total = 0")
        con.execute("UPDATE pedidos SET estado = 'pagado' WHERE folio = 1000007")
    mala = sospechosas(leer_wal(base))[0]
    sana = taller.recuperar("sana", f"recovery_target_xid = '{mala.xid}'\nrecovery_target_inclusive = off")
    with base.con() as con, sana.con() as buena:
        with con.transaction():
            hecho = devolver(con, buena, "pedidos", mala.xid, True)
        assert (hecho.corregidas, hecho.por_revisar) == (499, 1)
        fila = con.execute(
            f"SELECT antes_del_dano->>'total', ahora->>'estado' FROM pedidos_por_revisar_{mala.xid}"  # noqa: S608
        ).fetchone()
        assert fila == (str(total_de(1_000_007)), "pagado")
        con.execute("CREATE TABLE sin_llave (x int)")
        buena.execute("CREATE TABLE sin_llave (x int)")
        with pytest.raises(ValueError, match="llave primaria"):
            devolver(con, buena, "sin_llave", mala.xid, True)


def test_la_comparacion_nota_una_sola_venta_perdida(taller: Taller, tmp_path: Path) -> None:
    with taller.principal.con() as con:
        con.execute(ESQUEMA)
        testigo = Testigo(taller.principal.dsn, tmp_path / "t.jsonl", pausa=0.004)
        testigo.empezar()
        time.sleep(0.7)
        testigo.parar()
        bitacora = leer_bitacora(tmp_path / "t.jsonl")
        assert comparar(con, bitacora, []).perdidas == 0
        sola = next(
            a
            for a in bitacora
            if a.version == 1 and not any(b.folio == a.folio and b.version > 1 for b in bitacora)
        )
        con.execute("DELETE FROM pedidos WHERE folio = %s", (sola.folio,))
        assert (
            comparar(con, bitacora, [sola.xid]).perdidas
            == comparar(con, bitacora, [sola.xid]).perdidas_antes
            == 1
        )
