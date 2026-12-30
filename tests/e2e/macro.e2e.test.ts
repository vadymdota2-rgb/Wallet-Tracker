/*
 * Макро-глобус в настоящем браузере: npm run test:e2e.
 *
 * Тест поднимает собранное приложение (html/) на случайном порту, подменяет
 * ответ сервера образцом (tests/fixtures/macro.json — сборка wt_macro из
 * выдуманных наборов), закрывает сеть наружу и проверяет то, что видит
 * человек: глобус открыт без Премиума, легенда и списки стран по цветам,
 * карточка страны по касанию списка и самого глобуса, приближение (кнопки,
 * колесо, двойное касание), сбой сервера и копию на устройстве, 16 языков,
 * ширины 320–1280, арабский.
 */
import { after, before, describe, test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium, type Browser, type BrowserContext, type Page } from "playwright";
import { project } from "../../src/lib/macro.ts";

const HTML = fileURLToPath(new URL("../../html/", import.meta.url));
const TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
  ".png": "image/png", ".webp": "image/webp", ".json": "application/json", ".ttf": "font/ttf", ".ico": "image/x-icon",
};

interface Ind { v: number; p: number; at: string; pat: string; d: number; m: number; s: string; l?: number; n?: number }
const REAL = JSON.parse(await readFile(new URL("../fixtures/macro.json", import.meta.url), "utf8")) as {
  ok: true; at: number; countries: Record<string, { c: string; x?: number; xl?: number; xm?: number; i: Record<string, Ind> }>; now: number;
};
const HOW_N = 9;
const HOW_KEYS = Array.from({ length: HOW_N }, (_, k) => `mg_how_${k + 1}`);
const T = REAL.now;
const I18N = JSON.parse(await readFile(new URL("../../tools/i18n.json", import.meta.url), "utf8")) as Record<string, Record<string, string>>;
const LANGS = ["ar", "de", "en", "es", "fr", "hi", "id", "ja", "ko", "pl", "pt", "ru", "tr", "uk", "vi", "zh"];
const sp = (s: string | null) => (s ?? "").replace(/[⁦-⁩]/g, "").replace(/[\s  ]+/g, " ").trim();
const tr = (key: string, lang = "ru") => I18N[key]![lang]!;

let server: Server;
let base = "";
let browser: Browser;

before(async () => {
  server = createServer(async (req, res) => {
    const path = normalize(decodeURIComponent((req.url ?? "/").split("?")[0]!)).replace(/^(\.\.[/\\])+/, "");
    const file = join(HTML, path.endsWith("/") ? "index.html" : path);
    try {
      const body = await readFile(file.startsWith(HTML) ? file : join(HTML, "index.html"));
      res.writeHead(200, { "Content-Type": TYPES[extname(file)] ?? "application/octet-stream" }).end(body);
    } catch {
      res.writeHead(200, { "Content-Type": TYPES[".html"] }).end(await readFile(join(HTML, "index.html")));
    }
  });
  await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
  const addr = server.address();
  base = `http://127.0.0.1:${typeof addr === "object" && addr ? addr.port : 0}`;
  browser = await chromium.launch();
});

after(async () => {
  await browser?.close();
  await new Promise((ok) => server?.close(ok));
});

interface Opts {
  lang?: string;
  width?: number;
  /** Ответы /api/macro по очереди (последний — дальше всегда). */
  replies?: unknown[];
  store?: Record<string, string>;
  forcedColors?: boolean;
  /** План из bootstrap: по умолчанию Премиум. */
  plan?: string;
  dpr?: number;
  /** Крупный шрифт системы: масштаб всей страницы (1.3–2). */
  zoom?: number;
}
interface Opened { ctx: BrowserContext; page: Page; errors: string[]; external: string[] }

async function open(o: Opts = {}): Promise<Opened> {
  const lang = o.lang ?? "ru";
  const ctx = await browser.newContext({
    viewport: { width: o.width ?? 360, height: 780 }, locale: lang === "ar" ? "ar" : "ru-RU", timezoneId: "UTC",
    forcedColors: o.forcedColors ? "active" : "none", reducedMotion: "reduce", deviceScaleFactor: o.dpr ?? 1,
  });
  const page = await ctx.newPage();
  const errors: string[] = [];
  const external: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  await page.clock.setFixedTime(T * 1000);
  await ctx.route((url) => !url.href.startsWith(base), (r) => { external.push(r.request().url()); return r.abort(); });
  await ctx.route(`${base}/api/**`, (r) => r.fulfill({ contentType: "application/json", body: '{"ok":false}' }));
  await ctx.route(`${base}/api/bootstrap`, (r) => r.fulfill({ contentType: "application/json", body: JSON.stringify({ ok: true, me: { plan: o.plan ?? "premium" } }) }));
  let n = 0;
  const replies = o.replies ?? [REAL];
  await ctx.route(`${base}/api/macro`, async (r) => {
    const body = replies[Math.min(n, replies.length - 1)];
    n++;
    await r.fulfill({ contentType: "application/json", body: typeof body === "string" ? body : JSON.stringify(body) });
  });
  await page.addInitScript((a: { lang: string; store: Record<string, string> }) => {
    if (sessionStorage.getItem("e2e")) return;
    sessionStorage.setItem("e2e", "1");
    localStorage.clear();
    localStorage.setItem("wt-miniapp-v7", JSON.stringify({ state: { lang: a.lang, langPinned: true }, version: 9 }));
    for (const [k, v] of Object.entries(a.store)) localStorage.setItem(k, v);
  }, { lang, store: o.store ?? {} });
  await page.goto(`${base}/#tgWebAppData=${encodeURIComponent(`user=${encodeURIComponent('{"id":1}')}&hash=x`)}`);
  await page.evaluate(() => document.fonts.ready);
  // Заставка приложения лежит поверх экрана — касания глобуса «по координатам» шли бы в неё.
  await page.addStyleTag({ content: "#sp{display:none!important}" });
  if (o.zoom) await page.addStyleTag({ content: `html{zoom:${o.zoom}}` });
  // Внешние ссылки — что открыл бы Telegram (openExternal без Telegram — window.open).
  await page.evaluate(() => {
    (window as unknown as { opened: string[] }).opened = [];
    window.open = ((u: string) => { (window as unknown as { opened: string[] }).opened.push(u); return null; }) as typeof window.open;
  });
  await page.locator(".burger").click();
  await page.locator(".drawer-row", { hasText: tr("mg_title", lang) }).evaluate((el: HTMLElement) => el.click());
  return { ctx, page, errors, external };
}

const ready = async (page: Page) => {
  await page.locator(".mg-group").first().waitFor({ timeout: 15_000 });
  await page.locator("canvas.mg-globe").waitFor({ timeout: 15_000 });
};

function overflow(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const out: string[] = [];
    const W = document.documentElement.clientWidth;
    if (document.scrollingElement!.scrollWidth > W + 1) out.push(`страница шире экрана: ${document.scrollingElement!.scrollWidth} > ${W}`);
    for (const el of document.querySelectorAll<HTMLElement>(".sheet *")) {
      const r = el.getBoundingClientRect();
      if (!r.width || el.closest(".op-exps, .chips")) continue;
      if (r.left < -0.5 || r.right > W + 0.5) out.push(`${el.tagName}.${el.className} «${(el.textContent ?? "").slice(0, 40)}» ${r.left.toFixed(0)}–${r.right.toFixed(0)}`);
    }
    return out.slice(0, 8);
  });
}

/** Название страны так, как его покажет браузер (Intl.DisplayNames — как в экране). */
const NAME = (iso2: string, lang = "ru") => new Intl.DisplayNames([lang], { type: "region" }).of(iso2)!;
const COUNT = (c: string) => Object.values(REAL.countries).filter((x) => x.c === c).length;

describe("Макро-глобус", () => {
  test("без Премиума открыт; легенда, списки по цветам, источник; наружу — ничего", async () => {
    const { ctx, page, errors, external } = await open({ plan: "free" });
    await ready(page);
    const legend = (await page.locator(".mg-legend span").allInnerTexts()).map(sp);
    assert.deepEqual(legend, ["g", "y", "r", "n"].map((c) => `${tr(`mg_${c}`)} · ${COUNT(c)}`));
    assert.equal(await page.locator(".mg-chips .chip").count(), Object.keys(REAL.countries).length);
    assert.equal(sp(await page.locator(".lq-src:not(.mg-got):not(.mg-links)").innerText()), sp(tr("mg_src")));
    // «Как читать глобус» — сразу под легендой, девять пунктов по порядку.
    const how = page.locator("details.mg-how");
    assert.equal(sp(await how.locator("summary").innerText()), tr("mg_how_t"));
    assert.ok(await page.evaluate(() => {
      const legend = document.querySelector(".mg-legend");
      return legend?.nextElementSibling?.matches("details.mg-how") ?? false;
    }));
    await how.locator("summary").click();
    assert.deepEqual((await how.locator("li").allInnerTexts()).map(sp), HOW_KEYS.map((k) => sp(tr(k))));
    assert.equal(await page.locator(".sheet").getByText(tr("lk_title")).count(), 0);
    // В меню у глобуса нет замка, у платных разделов — есть.
    await page.locator(".burger").evaluate((el: HTMLElement) => el.click());
    assert.equal(await page.locator(".drawer-row", { hasText: tr("mg_title") }).locator(".drawer-lock").count(), 0);
    assert.ok(await page.locator(".drawer-row .drawer-lock").count() > 0);
    assert.match(await page.locator("canvas.mg-globe").getAttribute("aria-label") ?? "", new RegExp(`${tr("mg_g")} — ${COUNT("g")}`));
    assert.deepEqual(external.filter((u) => !u.startsWith("https://telegram.org/")), []);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("карточка страны: индекс, каждый показатель, норма, источник, было → стало; нет данных — так и сказано", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    const usa = REAL.countries["USA"]!;
    await page.locator(".mg-chips .chip", { hasText: NAME("US") }).click();
    const card = page.locator(".mg-card");
    assert.ok(sp(await card.locator(".mg-head").innerText()).includes(NAME("US")));
    assert.equal(sp(await card.locator(".mg-badge").innerText()), tr(`mg_${usa.c}`));
    assert.equal(await card.locator(".mg-ind").count(), 5);
    // Индекс экономики и его половины — числа сервера, полоски по ширине.
    const meters = card.locator(".mg-index .mg-meter");
    assert.equal(await meters.count(), 3);
    assert.deepEqual((await meters.locator("b").allInnerTexts()).map(Number), [usa.x, usa.xl, usa.xm]);
    assert.ok(sp(await meters.first().innerText()).startsWith(tr("mg_idx")));
    assert.match(await meters.first().locator("em").getAttribute("style") ?? "", new RegExp(`width: ${usa.x}%`));
    // У каждого показателя — норма страны, лучше или хуже нормы и откуда данные.
    const norms = (await card.locator(".mg-norm").allInnerTexts()).map(sp);
    assert.equal(norms.length, 5);
    assert.ok(norms[0]!.includes(sp(tr("mg_norm").replace("{x}", "2,0 %"))) && norms[0]!.includes(tr("mg_lv_good")), norms[0]!);
    assert.ok(norms[0]!.endsWith(tr("mg_from_oecd")), norms[0]!);
    assert.ok(norms[3]!.endsWith(tr("mg_from_wb")), norms[3]!);
    const cpi = sp(await card.locator(".mg-ind").first().innerText());
    assert.ok(cpi.includes(tr("mg_i_cpi")) && cpi.includes(tr(usa.i["cpi"]!.d > 0 ? "mg_good" : "mg_bad")), cpi);
    assert.ok(cpi.includes(usa.i["cpi"]!.v.toFixed(1).replace(".", ",")), cpi);
    // Почему такой цвет: фаза цикла ОЭСР и строка «что улучшается» с цифрами.
    assert.equal(sp(await card.locator(".mg-phase").innerText()), sp(tr("mg_phase").replace("{x}", tr("mg_ph_up"))));
    const up = sp(await card.locator(".mg-why-up").innerText());
    for (const k of ["cpi", "une", "gdp", "ip", "cli"]) assert.ok(up.includes(tr(`mg_s_${k}`)), `${k}: ${up}`);
    assert.equal(await card.locator(".mg-why-dn").count(), 0);
    // Место среди стран — у каждого показателя (стран в образце достаточно).
    assert.equal(await card.locator(".mg-rank").count(), 5);
    assert.match(sp(await card.locator(".mg-rank").first().innerText()), /\d+/);
    // Германия: ухудшается почти всё, фаза — спад.
    await page.locator(".mg-chips .chip", { hasText: NAME("DE") }).click();
    assert.ok(sp(await card.locator(".mg-why-dn").innerText()).includes(tr("mg_s_cpi")));
    assert.ok(sp(await card.locator(".mg-phase").innerText()).includes(tr("mg_ph_down")));
    // У Канады индикатор стоит на месте — фазы нет (не выдумываем); всё как обычно — «обычные колебания».
    await page.locator(".mg-chips .chip", { hasText: NAME("CA") }).click();
    assert.equal(await card.locator(".mg-phase").count(), 0);
    assert.equal(await card.locator(".mg-mark", { hasText: tr("mg_flat") }).count(), 4);
    // Франция: инфляция — от Евростата (у ОЭСР ряд старый).
    await page.locator(".mg-chips .chip", { hasText: NAME("FR") }).click();
    assert.ok(sp(await card.locator(".mg-norm").first().innerText()).endsWith(tr("mg_from_estat")));
    // Чили: безработица без нормы (истории мало) — норму не показываем, источник — да.
    await page.locator(".mg-chips .chip", { hasText: NAME("CL") }).click();
    assert.equal(sp(await card.locator(".mg-norm").nth(1).innerText()), tr("mg_from_oecd"));
    // Аргентина: только инфляция — серая, индекса нет.
    await page.locator(".mg-chips .chip", { hasText: NAME("AR") }).click();
    assert.equal(await card.locator(".mg-index").count(), 0);
    assert.equal(sp(await card.locator(".mg-badge").innerText()), tr("mg_n"));
    // У Японии нет инфляции и промышленности — «нет свежих данных».
    await page.locator(".mg-chips .chip", { hasText: NAME("JP") }).click();
    assert.equal(await card.locator(".mg-ind.miss").count(), 2);
    assert.match(sp(await card.locator(".mg-ind.miss").first().innerText()), new RegExp(tr("mg_miss")));
    // Повторное касание — карточка закрыта.
    await page.locator(".mg-chips .chip", { hasText: NAME("JP") }).click();
    assert.equal(await page.locator(".mg-card").count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("касание глобуса открывает страну под пальцем; приближение — кнопки, колесо, двойное касание", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    const cv = page.locator("canvas.mg-globe");
    const box = (await cv.boundingBox())!;
    // Начальный вид: центр — 10° в. д., 20° с. ш. (движение уменьшено — глобус стоит).
    const p = project(10.4, 51.1, 10, 20);
    const R = (box.width / 2) * 0.96;
    await page.mouse.click(box.x + box.width / 2 + p.x * R, box.y + box.height / 2 - p.y * R);
    await page.locator(".mg-card").waitFor();
    assert.ok(sp(await page.locator(".mg-head").innerText()).includes(NAME("DE")));
    // Кнопки: «+» — появляется «весь глобус», он возвращает масштаб.
    const zoom = page.locator(".mg-zoom button");
    assert.equal(await zoom.count(), 2);
    assert.equal(await zoom.nth(0).getAttribute("aria-label"), tr("mg_zoom_in"));
    await zoom.nth(0).click();
    assert.equal(await zoom.count(), 3);
    assert.equal(await zoom.nth(2).getAttribute("aria-label"), tr("mg_zoom_reset"));
    assert.match(await cv.getAttribute("class") ?? "", /zoomed/);
    await zoom.nth(2).click();
    assert.equal(await zoom.count(), 2);
    await zoom.nth(1).click(); // «−» на всём глобусе — меньше не бывает
    assert.equal(await zoom.count(), 2);
    // Колесо мыши над глобусом — приближает, страница при этом не листается.
    const y0 = await page.evaluate(() => document.querySelector(".sheet")?.scrollTop ?? 0);
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, -400);
    await zoom.nth(2).waitFor();
    assert.equal(await page.evaluate(() => document.querySelector(".sheet")?.scrollTop ?? 0), y0);
    await zoom.nth(2).click();
    // Двойное касание — приблизить.
    await page.mouse.dblclick(box.x + box.width / 2, box.y + box.height / 2);
    await zoom.nth(2).waitFor();
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сбой сервера — понятное «нет данных»; копия на устройстве — сразу", async () => {
    {
      const { ctx, page, errors } = await open({ replies: ['{"ok":false}'] });
      await page.getByText(tr("mg_err")).waitFor({ timeout: 15_000 });
      assert.equal(await page.locator(".mg-group").count(), 0);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
    {
      const good = JSON.stringify({ all: { at: T * 1000, v: REAL } });
      const { ctx, page, errors } = await open({ replies: ['{"ok":false}'], store: { "wt-macro-v1": good } });
      await ready(page);
      assert.equal(await page.locator(".mg-chips .chip").count(), Object.keys(REAL.countries).length);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
    {
      // Испорченная копия — не показывается.
      const bad = JSON.stringify({ all: { at: T * 1000, v: { ok: true, at: "x", countries: {} } } });
      const { ctx, page, errors } = await open({ replies: ['{"ok":false}'], store: { "wt-macro-v1": bad } });
      await page.getByText(tr("mg_err")).waitFor({ timeout: 15_000 });
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("16 языков: тексты свои, ничего не вылезает; арабский — справа налево", async () => {
    for (const lang of LANGS) {
      const { ctx, page, errors } = await open({ lang });
      await ready(page);
      assert.equal(sp(await page.locator(".lq-lead").first().innerText()), sp(tr("mg_sub", lang)), lang);
      assert.equal(sp(await page.locator(".lq-src:not(.mg-got):not(.mg-links)").innerText()), sp(tr("mg_src", lang)), lang);
      await page.locator(".mg-chips .chip").first().click();
      await page.locator(".mg-card").waitFor();
      await page.locator("details.mg-how summary").click();
      assert.equal(await page.locator("details.mg-how li").count(), HOW_N, lang);
      assert.deepEqual(await overflow(page), [], lang);
      if (lang === "ar") assert.equal(await page.evaluate(() => document.documentElement.dir), "rtl");
      assert.deepEqual(errors, [], lang);
      await ctx.close();
    }
  });

  test("источники: подписи, код набора Евростата, дата получения, ссылки на лицензию — открываются наружу", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    const src = sp(await page.locator(".lq-src").filter({ hasText: "prc_hicp_minr" }).innerText());
    assert.equal(src, sp(tr("mg_src")));
    for (const code of ["prc_hicp_minr", "une_rt_m", "namq_10_gdp", "CC BY 4.0", "The World Bank: Global Economic Monitor"]) {
      assert.ok(src.includes(code), code);
    }
    // Дата получения — по времени сборки ответа (10 января 2027 г. по UTC).
    const got = sp(await page.locator(".mg-got").innerText());
    assert.equal(got, sp(tr("mg_got").replace("{d}", new Intl.DateTimeFormat("ru", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(REAL.at * 1000))));
    const links = page.locator(".mg-links a");
    assert.deepEqual((await links.allInnerTexts()).map(sp),
      ["OECD Data Explorer", "Eurostat", "The World Bank: Global Economic Monitor", "CC BY 4.0", "Natural Earth"]);
    await links.nth(3).click();
    await links.nth(0).click();
    assert.deepEqual(await page.evaluate(() => (window as unknown as { opened: string[] }).opened),
      ["https://creativecommons.org/licenses/by/4.0/", "https://data-explorer.oecd.org/"]);
    // Страница приложения не ушла по ссылке.
    assert.equal(await page.locator("canvas.mg-globe").count(), 1);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("высокая контрастность: цвет страны и тренд видны не только цветом", async () => {
    const { ctx, page, errors } = await open({ forcedColors: true });
    await ready(page);
    // Легенда и заголовки групп — словами; в карточке — значок цвета словами,
    // у показателя — «улучшается/ухудшается/обычные колебания» и «лучше/хуже нормы».
    assert.deepEqual((await page.locator(".mg-group h3").allInnerTexts()).map(sp),
      ["g", "y", "r", "n"].map((c) => tr(`mg_${c}`)));
    await page.locator(".mg-chips .chip", { hasText: NAME("DE") }).click();
    const card = page.locator(".mg-card");
    assert.equal(sp(await card.locator(".mg-badge").innerText()), tr("mg_r"));
    const marks = (await card.locator(".mg-mark").allInnerTexts()).map(sp);
    assert.ok(marks.length > 0 && marks.every((m) => [tr("mg_good"), tr("mg_bad"), tr("mg_flat")].includes(m)), marks.join());
    assert.ok((await card.locator(".mg-lv").allInnerTexts()).every((t) => t.includes(tr("mg_lv_bad")) || t.includes(tr("mg_lv_ok"))));
    // Индекс — числом, не только полоской.
    assert.match(sp(await card.locator(".mg-meter.big b").innerText()), /^\d+$/);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("весь текст экрана читается: контраст не ниже 4,5:1 (WCAG AA)", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    await page.locator(".mg-chips .chip", { hasText: NAME("US") }).click();
    await page.locator("details.mg-how summary").click();
    const low = await page.evaluate(() => {
      const lum = (m: number[]) => {
        const f = (v: number) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
        return 0.2126 * f(m[0]!) + 0.7152 * f(m[1]!) + 0.0722 * f(m[2]!);
      };
      const bgOf = (el: Element | null): number[] => {
        for (let e = el; e; e = e.parentElement) {
          const m = getComputedStyle(e).backgroundColor.match(/[\d.]+/g)?.map(Number);
          if (m && (m.length < 4 || m[3]! > 0.5)) return m;
        }
        return [5, 10, 22];
      };
      const out: string[] = [];
      for (const el of document.querySelectorAll<HTMLElement>(".sheet *")) {
        if (el.closest("[aria-hidden='true'], canvas, .mg-badge")) continue;
        if (![...el.childNodes].some((n) => n.nodeType === 3 && (n.textContent ?? "").trim())) continue;
        const a = lum(getComputedStyle(el).color.match(/[\d.]+/g)!.map(Number));
        const b = lum(bgOf(el));
        const k = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        if (k < 4.5) out.push(`${el.tagName}.${el.className} «${(el.textContent ?? "").trim().slice(0, 20)}» ${k.toFixed(2)}`);
      }
      // Значок цвета страны: тёмный текст на цветной плашке.
      for (const el of document.querySelectorAll<HTMLElement>(".mg-badge")) {
        const a = lum(getComputedStyle(el).color.match(/[\d.]+/g)!.map(Number));
        const b = lum(getComputedStyle(el).backgroundColor.match(/[\d.]+/g)!.map(Number));
        const k = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        if (k < 4.5) out.push(`значок «${el.textContent}» ${k.toFixed(2)}`);
      }
      return out;
    });
    assert.deepEqual(low, []);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("экраны ×1, ×2, ×3: кнопки приближения и страны — не меньше 32 px", async () => {
    for (const dpr of [1, 2, 3]) {
      const { ctx, page, errors } = await open({ dpr });
      await ready(page);
      const small = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>(".mg-zoom button, .mg-chips .chip")]
        .map((el) => ({ el, b: el.getBoundingClientRect() }))
        .filter(({ b }) => b.width > 0 && (b.width < 31.5 || b.height < 31.5))
        .map(({ el, b }) => `${el.className || el.tagName} «${(el.textContent ?? "").slice(0, 8)}» ${Math.round(b.width)}×${Math.round(b.height)}`));
      assert.deepEqual(small, [], `×${dpr}`);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("ширины 320–1280, плотность ×1–×3, крупный шрифт 130–200 %: ничего не за краем", async () => {
    for (const [width, dpr, zoom] of [[320, 3, 0], [360, 2, 0], [414, 3, 0], [768, 1, 0], [1280, 1, 0],
      [320, 2, 1.3], [360, 2, 1.6], [360, 3, 2]] as const) {
      const { ctx, page, errors } = await open({ width, dpr, ...(zoom ? { zoom } : {}) });
      await ready(page);
      await page.locator(".mg-chips .chip", { hasText: NAME("US") }).click();
      await page.locator("details.mg-how summary").click();
      assert.deepEqual(await overflow(page), [], `${width}px ×${dpr} шрифт ${zoom || 1}`);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("ширины 320–1280", async () => {
    for (const width of [320, 375, 768, 1280]) {
      const { ctx, page, errors } = await open({ width });
      await ready(page);
      await page.locator(".mg-chips .chip").first().click();
      assert.deepEqual(await overflow(page), [], String(width));
      const box = (await page.locator("canvas.mg-globe").boundingBox())!;
      assert.ok(box.width > 200 && Math.abs(box.width - box.height) < 2, `${width}: ${box.width}×${box.height}`);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });
});
