import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

const errores = new WeakMap<Page, string[]>();
test.beforeEach(({ page }) => {
  const lista: string[] = [];
  errores.set(page, lista);
  page.on('pageerror', (e) => lista.push(String(e)));
  page.on('console', (m) => { if (['error', 'warning'].includes(m.type())) lista.push(m.text()); });
});
test.afterEach(({ page }) => { expect(errores.get(page) ?? []).toEqual([]); });

const entrar = async (page: Page) => {
  await page.addInitScript(() => { localStorage.setItem('rescate:descargo:v1', 'si'); });
  await page.goto('./');
};
const poner = (page: Page, valor: number) => page.locator('#punto').evaluate((e: HTMLInputElement, v) => {
  e.value = String(v);
  e.dispatchEvent(new Event('input', { bubbles: true }));
}, valor);
const numero = async (page: Page, id: string) => Number((await page.locator(id).textContent())!.replace(/\D/g, ''));
const forma = (page: Page, nombre: string) => page.locator('#formas button', { hasText: nombre });
const caso = (page: Page, nombre: string) => page.getByRole('radio', { name: nombre }).check();

test('pide aceptar el descargo y no deja cerrarlo con Escape', async ({ page }) => {
  await page.goto('./');
  const aviso = page.getByRole('dialog');
  await expect(aviso).toBeVisible();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await expect(aviso).toBeVisible();
  await expect(aviso.getByRole('button')).toBeDisabled();
  await aviso.getByRole('checkbox').check();
  await aviso.getByRole('button').click();
  await expect(aviso).toBeHidden();
  await page.reload();
  await expect(page.locator('#titulo')).toBeVisible();
  await expect(aviso).toBeHidden();
  await page.getByRole('button', { name: 'Condiciones de uso' }).click();
  await expect(aviso).toBeVisible();
});

test('mover el salvavidas reparte las ventas y avisa si el daño sigue', async ({ page }) => {
  await entrar(page);
  await poner(page, 0);
  const total = (await numero(page, '#quedan')) + (await numero(page, '#pierde'));
  let anterior = -1;
  for (const ms of [5000, 15000, 23000]) {
    await poner(page, ms);
    const quedan = await numero(page, '#quedan');
    expect(quedan).toBeGreaterThan(anterior);
    expect(quedan + (await numero(page, '#pierde'))).toBe(total);
    anterior = quedan;
  }
  await expect(page.locator('#juicio')).toContainText('Sin daño');
  await poner(page, 30000);
  await expect(page.locator('#juicio')).toContainText('Demasiado tarde');
  await expect(page.locator('#formas [aria-pressed=true]')).toHaveCount(0);
});

test('lo medido y lo que cuenta la página coinciden', async ({ page }) => {
  await entrar(page);
  for (const nombre of ['Borraron pedidos', 'Precios en cero', 'Quitaron la tabla']) {
    await caso(page, nombre);
    for (const cual of ['10 segundos antes', 'Justo antes del daño']) {
      await forma(page, cual).click();
      const medido = await numero(page, '#quedan');
      await poner(page, Number(await page.locator('#punto').inputValue()));
      expect(Math.abs((await numero(page, '#quedan')) - medido)).toBeLessThanOrEqual(5); // El control avanza de 10 en 10 ms.
    }
  }
});

test('cada caso cuenta su historia', async ({ page }) => {
  await entrar(page);
  await forma(page, 'Solo lo dañado').click();
  await expect(page.locator('#pierde')).toHaveText('0');
  await expect(page.locator('#juicio')).toContainText('volvieron a su lugar');
  await caso(page, 'Precios en cero');
  await forma(page, 'Solo lo dañado').click();
  await expect(page.locator('#juicio')).toContainText('recuperaron su total');
  await caso(page, 'Se perdió el disco');
  await expect(page.locator('#punto')).toBeDisabled();
  await expect(page.locator('#formas button')).toHaveCount(2);
  expect(await numero(page, '#pierde')).toBeGreaterThan(0);
  await forma(page, 'Con archivo y cinta').click();
  await expect(forma(page, 'Con archivo y cinta')).toHaveAttribute('aria-pressed', 'true');
});

test('se usa con el teclado', async ({ page }) => {
  await entrar(page);
  const punto = page.getByRole('slider', { name: 'Momento al que regresa la base' });
  await punto.focus();
  await page.keyboard.press('Home');
  await expect(page.locator('#quedan')).toHaveText('1');
  await expect(punto).toHaveAttribute('aria-valuetext', /Segundo 0\.0/);
  await page.keyboard.press('ArrowRight');
  expect(await punto.inputValue()).toBe('10');
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`accesible y sin desbordes (${colorScheme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
    await entrar(page);
    const { width: suyo, height } = page.viewportSize()!;
    for (const nombre of ['Se perdió el disco', 'Borraron pedidos']) {
      await caso(page, nombre);
      expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => [v.id, v.nodes.map((x) => x.target)])).toEqual([]);
      for (const width of [320, suyo]) {
        await page.setViewportSize({ width, height });
        expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
        const letrero = (await page.locator('#dano-letrero').boundingBox())!;
        expect(letrero.x).toBeGreaterThanOrEqual(0);
      }
    }
  });
}
