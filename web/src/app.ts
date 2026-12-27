import './estilo.css';
import datos from './simulacros.json';
import { descargo } from './descargo.ts';

interface Forma {
  nombre: string;
  fases: Record<string, number>;
  total_s: number;
  cuenta: { confirmadas: number; perdidas: number; perdidas_antes: number; segundos_perdidos: number; danadas: number } | null;
  devuelto: { repuestas: number; corregidas: number; por_revisar: number } | null;
}
interface Caso { dano: number; segundo?: number; filas: number; saltos: number[]; formas: Forma[] }
type Nombre = 'borrado' | 'precios' | 'tabla' | 'disco';

const $ = <T extends Element = HTMLElement>(id: string) => document.getElementById(id) as unknown as T;
const n = (x: number) => x.toLocaleString('es-MX');
const cuantas = (x: number, una: string, varias: string) => `${n(x)} ${x === 1 ? una : varias}`;
const seg = (x: number) => `${x.toLocaleString('es-MX', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`;

const casos = datos.casos as unknown as Record<Nombre, Caso>;
const HISTORIA: Record<Nombre, (c: Caso) => string> = {
  borrado: () => 'Alguien corrió un borrado sin filtro y la tienda siguió vendiendo. Mueve el salvavidas: todo lo que quede a su derecha se pierde.',
  precios: () => 'Un cambio sin filtro dejó todos los totales en cero y nadie lo notó por unos segundos. Mueve el salvavidas para elegir a qué momento regresar.',
  tabla: () => 'Alguien quitó la tabla de pedidos en la base equivocada. Desde ese momento ninguna venta se pudo guardar.',
  disco: () => 'La base desapareció con todo y su disco. Aquí no se elige el momento: se recupera hasta donde haya alcanzado a salir la bitácora.',
};
const LETRERO: Record<Nombre, string> = { borrado: 'Aquí borraron', precios: 'Aquí los pusieron en cero', tabla: 'Aquí la quitaron', disco: 'Aquí se perdió' };
const TITULO: Record<string, string> = {
  'con margen': '10 segundos antes', 'al segundo': 'El segundo anterior', 'justo antes': 'Justo antes del daño', 'solo lo dañado': 'Solo lo dañado',
  'solo el archivo': 'Solo con el archivo', 'archivo y cinta': 'Con archivo y cinta',
};
const DETALLE: Record<string, string> = {
  'con margen': 'Lo que se hace cuando no hay hora exacta.', 'al segundo': 'Aunque sepas la hora, se va hasta un segundo de ventas.',
  'justo antes': 'Busca la transacción en la bitácora.', 'solo lo dañado': 'La tienda nunca deja de vender.',
  'solo el archivo': 'La bitácora sale por partes completas.', 'archivo y cinta': 'Otra máquina la recibe conforme se escribe.',
};

const cinta = $('cinta');
const punto = $<HTMLInputElement>('punto');
let nombre: Nombre = 'borrado';
let caso = casos.borrado;
let ventas: number[] = [];
let forma: Forma | undefined;

/** Cuántas ventas se habían confirmado en ese milisegundo. */
const hasta = (ms: number) => {
  let a = 0, b = ventas.length;
  while (a < b) { const m = (a + b) >> 1; if (ventas[m]! <= ms) a = m + 1; else b = m; }
  return a;
};

function onda(fin: number): string {
  const barras = 150, conteo = new Array<number>(barras).fill(0);
  for (const v of ventas) conteo[Math.min(barras - 1, Math.floor((v / fin) * barras))]!++;
  const tope = Math.max(...conteo);
  return conteo.map((c, i) => {
    const alto = (c / tope) * 92, x = (i * 1000) / barras + 1;
    return c ? `M${x.toFixed(1)} ${(50 - alto / 2).toFixed(1)}h4.6v${alto.toFixed(1)}h-4.6z` : '';
  }).join('');
}

function elegirCaso(cual: Nombre) {
  nombre = cual;
  caso = casos[cual];
  let t = 0;
  ventas = caso.saltos.map((s) => (t += s));
  // En la tabla quitada no hay ventas después del daño; un poco de aire deja ver dónde fue.
  const fin = Math.max(ventas.at(-1)!, caso.dano) * (cual === 'tabla' || cual === 'disco' ? 1.12 : 1);
  punto.max = String(Math.ceil(fin / 10) * 10);
  punto.disabled = cual === 'disco';
  const d = onda(fin);
  $('onda-queda').setAttribute('d', d);
  $('onda-va').setAttribute('d', d);
  cinta.style.setProperty('--d', `${(caso.dano / Number(punto.max)) * 100}%`);
  $('dano-letrero').textContent = LETRERO[cual];
  $('historia').textContent = HISTORIA[cual](caso);
  $('extremo-final').textContent = cual === 'disco' ? '' : 'Se dan cuenta';
  $('formas').replaceChildren(...caso.formas.map(fila));
  elegirForma(caso.formas[0]!);
}

function fila(f: Forma): HTMLButtonElement {
  const b = document.createElement('button');
  b.type = 'button';
  const c = f.cuenta!;
  const trozo = (etiqueta: string, texto: string, clase = '') => {
    const e = document.createElement(etiqueta);
    e.textContent = texto;
    e.className = clase;
    b.append(e, ' ');
  };
  trozo('strong', TITULO[f.nombre]!);
  trozo('span', seg(f.total_s), 'tiempo');
  const revisar = f.devuelto?.por_revisar;
  trozo('span', c.perdidas ? `Pierde ${cuantas(c.perdidas, 'venta', 'ventas')}` : `No pierde ninguna${revisar ? `; deja ${n(revisar)} por revisar` : ' venta'}`, c.perdidas ? 'mal' : '');
  trozo('span', nombre === 'tabla' && f.nombre === 'solo lo dañado' ? 'Vuelve a vender en cuanto regresa la tabla.' : DETALLE[f.nombre]!);
  b.addEventListener('click', () => {
    elegirForma(f);
    if (cinta.getBoundingClientRect().top < 0) $('titulo').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  });
  return b;
}

function elegirForma(f: Forma) {
  forma = f;
  cinta.classList.add('anima');
  const c = f.cuenta!;
  const donde: Record<string, number> = {
    'con margen': caso.dano - 10_000, 'al segundo': caso.segundo ?? caso.dano, 'justo antes': caso.dano, 'solo lo dañado': Number(punto.max),
    'solo el archivo': ventas[ventas.length - c.perdidas - 1] ?? 0, 'archivo y cinta': caso.dano,
  };
  punto.value = String(donde[f.nombre]!);
  pintar();
}

function pintar() {
  const ms = Number(punto.value);
  cinta.style.setProperty('--p', `${(ms / Number(punto.max)) * 100}%`);
  $('formas').querySelectorAll('button').forEach((b, i) => b.setAttribute('aria-pressed', String(caso.formas[i] === forma)));
  const conserva = forma ? forma.cuenta!.confirmadas - forma.cuenta!.perdidas : hasta(ms);
  const pierde = forma ? forma.cuenta!.perdidas : ventas.length - conserva;
  $('quedan').textContent = n(conserva);
  $('quedan-que').textContent = conserva === 1 ? 'venta se queda' : 'ventas se quedan';
  $('pierde').textContent = n(pierde);
  $('pierde-que').textContent = pierde === 1 ? 'se pierde' : 'se pierden';
  const texto = juicio(ms);
  $('juicio').textContent = texto;
  punto.setAttribute('aria-valuetext', `Segundo ${(ms / 1000).toFixed(1)}: ${n(conserva)} ventas se quedan, ${n(pierde)} se pierden`);
}

function juicio(ms: number): string {
  if (forma) {
    const c = forma.cuenta!, tardo = `Lista en ${seg(forma.total_s)}.`;
    switch (forma.nombre) {
      case 'con margen': case 'al segundo':
        return `Sin daño, pero ${cuantas(c.perdidas_antes, 'venta perdida se hizo', 'ventas perdidas se hicieron')} antes del error y estaban bien. ${tardo}`;
      case 'justo antes':
        return nombre === 'tabla' ? `Todo lo que se había vendido sigue ahí. ${tardo}` : `Ninguna de antes se pierde. Las que se van son las que se hicieron después del error. ${tardo}`;
      case 'solo lo dañado': {
        const r = forma.devuelto;
        if (!r) return `La tabla volvió completa a la base en uso. ${tardo}`;
        const hecho = r.repuestas ? `${cuantas(r.repuestas, 'pedido volvió', 'pedidos volvieron')} a su lugar` : `${cuantas(r.corregidas, 'pedido recuperó', 'pedidos recuperaron')} su total`;
        const duda = r.por_revisar ? ` Otros ${n(r.por_revisar)} ya los había tocado alguien: quedan apartados para que una persona decida.` : ' y no se perdió nada de lo que se vendió después.';
        return `${hecho}${r.por_revisar ? '.' : ''}${duda} ${tardo}`;
      }
      case 'solo el archivo':
        return `Se fueron los últimos ${seg(c.segundos_perdidos)} de ventas, que todavía no salían de la máquina. ${tardo}`;
      default:
        return c.perdidas ? `${c.perdidas === 1 ? 'Falta una sola venta: iba en camino a la otra máquina' : `Faltan ${n(c.perdidas)} ventas: iban en camino a la otra máquina`} cuando se perdió el disco. ${tardo}` : `La otra máquina ya tenía hasta la última venta confirmada. ${tardo}`;
    }
  }
  if (ms >= caso.dano) {
    return { borrado: `Demasiado tarde: ${n(caso.filas)} pedidos siguen borrados.`, precios: `Demasiado tarde: ${n(caso.filas)} pedidos siguen en cero.`, tabla: 'Demasiado tarde: la tabla sigue sin existir.', disco: '' }[nombre];
  }
  const antes = hasta(caso.dano) - hasta(ms);
  return antes ? `Sin daño, pero ${cuantas(antes, 'venta que se pierde se hizo', 'ventas que se pierden se hicieron')} antes del error.` : 'Sin daño y sin perder nada de antes.';
}

punto.addEventListener('input', () => { forma = undefined; cinta.classList.remove('anima'); pintar(); });
document.querySelectorAll<HTMLInputElement>('[name=caso]').forEach((r) => r.addEventListener('change', () => elegirCaso(r.value as Nombre)));

// ---- Copia dañada, tamaños y versiones
const copia = datos.copia as unknown as Forma[];
const anterior = copia.find((f) => f.nombre === 'la copia anterior')!;
$('copia').textContent = `En otro simulacro se echaron a perder 64 bytes de la última copia de seguridad. La revisión lo detectó en ${seg(copia[0]!.total_s)} y la restauración se negó a usarla. Con la copia anterior y la bitácora, la base quedó lista en ${seg(anterior.total_s)}, con sus ${n(anterior.cuenta!.confirmadas)} ventas completas. Por eso se guardan dos copias y cada una se revisa al terminar.`;

const tardanza = datos.tamanos.map((t) => ({ mb: t.mb, copiar: t.fases['copiar archivos'], repetir: t.fases['repetir la bitácora'] }));
const mayor = Math.max(...tardanza.map((t) => t.copiar + t.repetir));
$('tamanos').replaceChildren(...tardanza.flatMap((t) => {
  const titulo = document.createElement('h3');
  titulo.textContent = t.mb < 1000 ? `${n(t.mb)} MB` : `${(t.mb / 1024).toLocaleString('es-MX', { maximumFractionDigits: 1 })} GB`;
  const barra = document.createElement('div');
  barra.className = 'barra-t';
  for (const [clase, valor] of [['c-copiar', t.copiar], ['c-repetir', t.repetir]] as const) {
    const i = document.createElement('i');
    i.className = clase;
    i.style.width = `${(valor / mayor) * 78}%`;
    barra.append(i);
  }
  const total = document.createElement('span');
  total.textContent = seg(t.copiar + t.repetir);
  const lectura = document.createElement('span');
  lectura.className = 'oculto';
  lectura.textContent = `: ${seg(t.copiar)} en copiar archivos y ${seg(t.repetir)} en repetir la bitácora`;
  barra.append(total, lectura);
  return [titulo, barra];
}));

const fecha = new Date(`${datos.fecha}T12:00:00`).toLocaleDateString('es-MX', { day: 'numeric', month: 'long', year: 'numeric' });
$('real').textContent = `Los desastres pasaron de verdad el ${fecha}, en tres máquinas de laboratorio con PostgreSQL ${datos.versiones.postgresql} y pgBackRest ${datos.versiones.pgbackrest}. La cinta muestra la hora real de cada venta. La tienda y sus pedidos son inventados. Al mover el salvavidas a mano, la página cuenta las ventas de esa cinta; al elegir una recuperación, muestra lo que se midió.`;

elegirCaso((document.querySelector<HTMLInputElement>('[name=caso]:checked')?.value as Nombre | undefined) ?? 'borrado');
void descargo();
