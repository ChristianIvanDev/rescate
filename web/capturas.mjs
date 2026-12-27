// Capturas para el README y la vista previa. Primero `npm run build`; luego `node capturas.mjs [carpeta] [todas]`.
import { spawn } from 'node:child_process';
import { chromium } from '@playwright/test';

const carpeta = process.argv[2] ?? '../docs';
const servidor = spawn(process.execPath, ['node_modules/http-server/bin/http-server', 'dist', '-a', '127.0.0.1', '-p', '4387', '-c-1', '-s']);
const n = await chromium.launch({ channel: 'chrome' });
const foto = async (nombre, width, height, colorScheme, preparar, opciones = {}) => {
  const p = await (await n.newContext({ bypassCSP: true, viewport: { width, height }, colorScheme, reducedMotion: 'reduce' })).newPage();
  p.on('console', (m) => { if (['error', 'warning'].includes(m.type())) console.log(nombre, m.text()); });
  p.on('pageerror', (e) => console.log(nombre, String(e)));
  await p.addInitScript(() => localStorage.setItem('rescate:descargo:v1', 'si'));
  await p.goto('http://127.0.0.1:4387/', { waitUntil: 'networkidle' });
  await preparar?.(p);
  await p.screenshot({ path: nombre, ...opciones });
};
try {
  for (let i = 0; i < 60 && !(await fetch('http://127.0.0.1:4387/').catch(() => null)); i++) await new Promise((r) => setTimeout(r, 250));
  await foto(`${carpeta}/demo.png`, 1440, 1240, 'light');
  await foto('public/og.png', 1200, 630, 'light');
  if (process.argv[3]) {
    await foto(`${carpeta}/movil.png`, 390, 844, 'light', null, { fullPage: true });
    await foto(`${carpeta}/oscura.png`, 1280, 900, 'dark', (p) => p.getByRole('radio', { name: 'Se perdió el disco' }).check(), { fullPage: true });
  }
} finally {
  await n.close();
  servidor.kill();
}
