const CLAVE = 'rescate:descargo:v1';
const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

/** Pide aceptar las condiciones antes de usar la página, y lo recuerda. La promesa se cumple al aceptar. */
export function descargo(): Promise<void> {
  const { promise, resolve } = Promise.withResolvers<void>();
  const dialogo = $<HTMLDialogElement>('descargo');
  const acepto = $<HTMLInputElement>('acepto');
  const continuar = $<HTMLButtonElement>('continuar');
  let yaAcepto = false;
  try { yaAcepto = localStorage.getItem(CLAVE) === 'si'; } catch { /* sin almacenamiento se pregunta cada vez */ }
  acepto.addEventListener('change', () => { continuar.disabled = !acepto.checked; });
  continuar.addEventListener('click', () => {
    yaAcepto = true;
    try { localStorage.setItem(CLAVE, 'si'); } catch { /* igual se puede usar */ }
    dialogo.close();
    resolve();
  });
  dialogo.addEventListener('cancel', (e) => { if (!yaAcepto) e.preventDefault(); });
  // Chrome cierra el diálogo con un segundo Escape aunque se cancele el primero.
  dialogo.addEventListener('close', () => { if (!yaAcepto) dialogo.showModal(); });
  $('ver-descargo').addEventListener('click', () => {
    acepto.checked = yaAcepto;
    continuar.disabled = !yaAcepto;
    dialogo.showModal();
  });
  if (yaAcepto) resolve(); else dialogo.showModal();
  return promise;
}
