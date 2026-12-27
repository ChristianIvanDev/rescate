-- Una tienda mínima. "version" cuenta los movimientos de cada pedido: así se sabe cuál fue el último que sobrevivió.
CREATE TABLE pedidos (
    folio    bigint      PRIMARY KEY,
    cliente  text        NOT NULL,
    total    bigint      NOT NULL CHECK (total >= 0),
    estado   text        NOT NULL DEFAULT 'nuevo',
    version  integer     NOT NULL DEFAULT 1,
    cambiado timestamptz NOT NULL DEFAULT clock_timestamp()
);
