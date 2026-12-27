// Junta los resultados de los simulacros en lo que usa la página: `node datos.mjs <carpeta con los artefactos de CI>`.
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const carpeta = process.argv[2];
const leer = (artefacto, nombre) => JSON.parse(readFileSync(join(carpeta, artefacto, `${nombre}.json`), 'utf8'));
const formas = (r) => r.formas.map(({ nombre, fases, total_s, cuenta, devuelto }) => ({ nombre, fases, total_s, cuenta, devuelto }));

const casos = {};
for (const nombre of ['borrado', 'precios', 'tabla', 'disco']) {
  const r = leer(`${nombre}-100`, nombre);
  const { ventas_ms: ventas, dano_ms: dano, inicio } = r.cinta;
  // Regresar a una hora tiene que dar aquí lo mismo que dio la recuperación de verdad.
  if (inicio) {
    const desde = Date.parse(inicio);
    const hora = Date.parse(r.dano.hora);
    for (const [forma, limite] of [['con margen', hora - 10_000], ['al segundo', Math.floor(hora / 1000) * 1000]]) {
      const aqui = ventas.filter((v) => desde + v <= limite).length;
      const alla = r.formas.find((f) => f.nombre === forma).conservadas;
      if (Math.abs(aqui - alla) > 2) throw new Error(`${nombre}, ${forma}: aquí ${aqui}, en el simulacro ${alla}`);
    }
  }
  casos[nombre] = {
    dano, ...(inicio ? { segundo: Math.floor(Date.parse(r.dano.hora) / 1000) * 1000 - Date.parse(inicio) } : {}),
    filas: r.dano ? r.dano.borradas + r.dano.cambiadas : 0,
    saltos: ventas.map((v, i) => v - (ventas[i - 1] ?? 0)),
    formas: formas(r),
  };
}
const copia = leer('copia-100', 'copia');
const tamanos = [100, 1000, 2000].map((mb) => {
  const r = leer(`borrado-${mb}`, 'borrado');
  return { mb: r.tamano_mb, copia_s: r.copia_s, copia_mb: r.copia_mb, fases: r.formas.find((f) => f.nombre === 'justo antes').fases };
});
const versiones = leer('borrado-100', 'borrado').versiones;
writeFileSync('src/simulacros.json', JSON.stringify({ versiones, fecha: copia.fecha, casos, copia: formas(copia), tamanos }) + '\n');
console.log(tamanos, Object.entries(casos).map(([n, c]) => [n, ...c.formas.map((f) => `${f.nombre} ${f.total_s} s, pierde ${f.cuenta.perdidas} (${f.cuenta.perdidas_antes}), dañadas ${f.cuenta.danadas}, ${JSON.stringify(f.devuelto)}`)]));
console.log(copia.formas);
