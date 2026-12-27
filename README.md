# Rescate

Recupera una base PostgreSQL a justo antes del error y cuenta cuántas ventas se perdieron. PostgreSQL, pgBackRest, Ansible y Python.

*Point-in-time recovery drills for PostgreSQL: cause a real disaster, recover several ways, and measure exactly what was lost and how long it took.*

[Pruébalo en la página](https://christianivandev.github.io/rescate/): elige a qué segundo regresar y mira qué se salva.

![Una cinta con las ventas de la tienda, partida por un salvavidas: a la izquierda las que se quedan y a la derecha las que se pierden](docs/demo.png)

## Qué resuelve

Casi todos tienen copias de seguridad. Pocos saben cuánto perderían al usarlas. Rescate provoca el desastre en un laboratorio, recupera la base de varias formas y compara el resultado contra una lista, guardada por fuera, de cada venta que la base confirmó.

- **Encuentra el daño.** Lee la bitácora (WAL) y dice qué transacción borró o cambió miles de filas.
- **Regresa a justo antes.** No a una hora aproximada: a la transacción anterior.
- **Devuelve solo lo dañado.** Repone esas filas en la base en uso y conserva lo que se vendió después. Si alguien ya tocó una, la aparta para que una persona decida.
- **Aguanta perder el disco.** Otra máquina recibe la bitácora conforme se escribe.

## Qué midieron los simulacros

TABLA

El tiempo incluye encontrar el daño cuando hizo falta. Son máquinas de GitHub de 4 núcleos, con las tres del laboratorio en la misma: en tus servidores será otro. Cada corrida cambia un poco.

## Cómo está armado

```
base ──archivo cada 16 MB o cada minuto──▶ bodega (copias cifradas) ──▶ prueba (aquí se recupera)
  └──────cinta: bitácora al instante──────▶
```

| Archivo | Qué hace |
| --- | --- |
| `rescate/buscar.py` | Encuentra en la bitácora la transacción que hizo el daño. |
| `rescate/devolver.py` | Regresa a la base en uso solo las filas dañadas. |
| `rescate/testigo.py`, `comparar.py` | Vende, anota lo confirmado y cuenta lo que falta. |
| `rescate/simulacro.py` | Provoca cada desastre y mide cada recuperación. |
| `infra` | Los playbooks: PostgreSQL, pgBackRest por TLS, cinta y copias programadas. |
| `web` | La página, con los resultados de una corrida. |

El porqué de cada elección está en [DECISIONES.md](DECISIONES.md).

## Correr un simulacro

Necesita Linux con Docker, Python 3.12 o posterior y unos 5 GB libres.

```sh
pip install -e '.[ansible]'
ansible-galaxy collection install --no-deps -r infra/requirements.yml
docker compose up -d --build
(cd infra && ansible-playbook preparar.yml)
rescate simulacro borrado --acepto
```

Hay cinco: `borrado`, `precios`, `tabla`, `disco` y `copia`. Las contraseñas y los certificados se crean solos en `infra/.secretos`, que no se sube.

**Guarda aparte `infra/.secretos/clave_cifrado`.** Sin ella las copias no se pueden leer.

## Usarlo con tu base

1. Junta en una carpeta los segmentos de bitácora de esas horas y busca el daño:

   ```sh
   rescate buscar carpeta --acepto
   ```

2. Recupera una copia aparte hasta justo antes, con el número que dio:

   ```sh
   pgbackrest --stanza=principal --type=xid --target=5368 --target-exclusive --target-action=promote restore
   ```

3. Devuelve lo dañado. Usa `--cambio-filas` si la transacción cambió filas y no solo las borró:

   ```sh
   rescate devolver pedidos --xid 5368 --viva "host=base dbname=tienda" --sana "host=prueba dbname=tienda" --acepto
   ```

Mientras lo hace, los demás pueden leer la tabla pero no escribir en ella. Todo ocurre en una transacción: queda completo o no queda nada.

## Límites

- `devolver` necesita llave primaria y las mismas columnas en las dos bases. Va tabla por tabla: si hay llaves foráneas, primero la tabla principal.
- Una fila borrada a propósito después del daño volvería a aparecer.
- No se revisan transacciones en dos fases (`PREPARE TRANSACTION`).
- El laboratorio usa contenedores con permisos amplios para correr systemd. No copies ese `compose.yaml` a producción.

## Pruebas

```sh
pip install -e '.[dev]' && pytest -n 2
```

Usan un PostgreSQL 18 de verdad; `RESCATE_PG_BIN` dice dónde están sus programas. En cada cambio, GitHub prepara las tres máquinas desde cero, revisa que repetir los playbooks no cambie nada y corre los cinco simulacros.

## Condiciones

Se ofrece sin garantía, con licencia [MIT](LICENSE). La tienda y sus pedidos son inventados. Ensáyalo en una copia antes de usarlo en una base real.
