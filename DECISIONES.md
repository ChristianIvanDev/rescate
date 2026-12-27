# Decisiones

## Un testigo afuera de la base

Para saber cuánto se perdió hace falta algo que sepa qué había. Preguntárselo a la base recuperada no sirve: solo conoce lo que le quedó. Por eso un cliente aparte vende sin parar y anota cada venta después de que la base le confirmó que la guardó. Si estaba en la lista y ya no está en la base, se perdió.

Cuando la conexión se corta justo al confirmar, no hay forma de saber si quedó. Esas ventas no cuentan ni a favor ni en contra, y el resultado dice cuántas fueron.

## Volver a una transacción, no a una hora

Lo común es regresar a una hora. Pero nadie recuerda la hora exacta de un error, y cada segundo de margen son ventas buenas que se tiran. La bitácora de PostgreSQL (WAL) sí la tiene: `pg_waldump` muestra cuántas filas borró o cambió cada transacción. Con ese número se recupera hasta justo antes, sin incluirla.

Solo cuentan las transacciones confirmadas, y los puntos de guardado se suman a la que los contiene. Las transacciones en dos fases (`PREPARE TRANSACTION`) no se revisan.

## Devolver solo lo dañado

Volver atrás toda la base también borra lo que se vendió después del error. Si la base sigue en uso, conviene recuperar una copia aparte y pasar solo las filas afectadas.

Se corrige una fila únicamente si la última que la tocó fue la transacción dañina, algo que PostgreSQL guarda en `xmin`. Si alguien ya la cambió después, no se adivina cuál valor vale: quedan los dos en una tabla para que una persona decida.

Una fila que se borró a propósito después del daño volvería a aparecer. `buscar` muestra si hubo borrados posteriores, para revisarlos antes.

## Archivo y cinta

El archivo de bitácora se manda completo cada 16 MB o cada minuto. Si el disco se pierde, se va con él lo que todavía no salía. La cinta es `pg_receivewal` en otra máquina: recibe la bitácora conforme se escribe.

No se espera a que la cinta confirme cada venta. Así, si la bodega se cae, la tienda sigue; a cambio puede perderse lo último que iba en camino. En los simulacros fue entre cero y una venta. Quien necesite cero puede exigirlo con `synchronous_standby_names`, y entonces la tienda depende de dos máquinas.

La cinta usa una ranura de replicación, que guarda bitácora mientras la bodega no responde. Tiene un tope de 2 GB para que no llene el disco de la base.

El archivo sale en paralelo (`archive-async`). De uno en uno no alcanzaba: al cargar varios GB la bitácora crecía más rápido de lo que se guardaba, y la copia de seguridad fallaba por esperarla.

## La copia vive en otra máquina

pgBackRest habla por TLS con certificados propios: cada máquina solo acepta a las que conoce. Las copias se cifran en la bodega. La máquina de pruebas tiene apagado el archivado, porque una base recuperada que escribiera ahí mezclaría su historia con la de la verdadera.

## Una copia que nadie ha restaurado no cuenta

Uno de los simulacros daña a propósito unos bytes de la última copia. `pgbackrest verify` lo detecta y la restauración se niega a usarla. Por eso cada copia programada se verifica al terminar y se guardan dos completas: con la anterior y la bitácora se llega al mismo punto.

Después de cada recuperación, `pg_amcheck` recorre las tablas y sus índices.

## Contenedores con systemd

Los playbooks preparan servicios y horarios como en un servidor. Para probarlos sin servidores, cada máquina es un contenedor Debian con systemd, que necesita permisos amplios. Es solo para el laboratorio.
