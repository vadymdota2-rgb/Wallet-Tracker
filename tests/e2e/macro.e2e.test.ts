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
import { center, project, validShapes } from "../../src/lib/macro.ts";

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
const GLOBE = validShapes(JSON.parse(await readFile(new URL("../../src/assets/globe.json", import.meta.url), "utf8")));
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
  height?: number;
  /** Глобус крутится сам (по умолчанию — «меньше движения», он стоит). */
  motion?: boolean;
  realClock?: boolean;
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
    viewport: { width: o.width ?? 360, height: o.height ?? 780 }, locale: lang === "ar" ? "ar" : "ru-RU", timezoneId: "UTC",
    forcedColors: o.forcedColors ? "active" : "none", reducedMotion: o.motion ? "no-preference" : "reduce",
    deviceScaleFactor: o.dpr ?? 1,
  });
  const page = await ctx.newPage();
  const errors: string[] = [];
  const external: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  // Настоящие часы — только для замера кадров: подставные гонят кадры своим таймером.
  if (!o.realClock) await page.clock.setFixedTime(T * 1000);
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
    // Боливия: безработица — от МОТ (без сезонной поправки, к кварталу год назад).
    await page.locator(".mg-chips .chip", { hasText: NAME("BO") }).click();
    assert.ok(sp(await card.locator(".mg-norm").nth(1).innerText()).endsWith(tr("mg_from_ilo")));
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
    // Глобус — целиком на экране (над ним текст и поиск: на узком экране и с
    // другими шрифтами его низ уходит за край, касание туда не попало бы).
    await cv.evaluate((el) => el.scrollIntoView({ block: "center" }));
    const box = (await cv.boundingBox())!;
    // Начальный вид: центр — 10° в. д., 20° с. ш. (движение уменьшено — глобус стоит).
    const p = project(10.4, 51.1, 10, 20);
    const R = (box.width / 2) * 0.96;
    await page.mouse.click(box.x + box.width / 2 + p.x * R, box.y + box.height / 2 - p.y * R);
    await page.locator(".mg-card").waitFor();
    assert.ok(sp(await page.locator(".mg-head").innerText()).includes(NAME("DE")));
    // ДР Конго — данных нет ни в одном источнике: карточка так и говорит, индекса и показателей нет.
    // Глобус уже повернулся к выбранной Германии: центр вида — её центр.
    const [dl, dt] = center(GLOBE.find((x) => x.id === "DEU")!);
    const cd = project(23.6, -2.9, dl, dt);
    await page.mouse.click(box.x + box.width / 2 + cd.x * R, box.y + box.height / 2 - cd.y * R);
    await page.waitForTimeout(400); // второе касание — не «двойное»
    await page.locator(".mg-head", { hasText: NAME("CD") }).waitFor();
    assert.equal(sp(await page.locator(".mg-none").innerText()), sp(tr("mg_none")));
    assert.equal(await page.locator(".mg-card .mg-ind, .mg-card .mg-index").count(), 0);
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
      // США: у ВВП — квартал, подписанный на этом языке (не «Q3» на всех).
      await page.locator(".mg-chips .chip", { hasText: NAME("US", lang) }).click();
      await page.locator(".mg-card").waitFor();
      const gdp = sp(await page.locator(".mg-ind").nth(2).innerText());
      const q = sp(tr("mg_q", lang).replace("{q}", "3").replace("{y}", "2026"));
      assert.ok(gdp.includes(q), `${lang}: ${gdp}`);
      if (lang !== "en" && lang !== "de") assert.ok(!/\bQ3\b/.test(gdp), `${lang}: ${gdp}`);
      await page.locator("details.mg-how summary").click();
      assert.equal(await page.locator("details.mg-how li").count(), HOW_N, lang);
      // Ни одного ключа вместо текста.
      assert.deepEqual((await page.locator(".sheet").innerText()).match(/\b(mg|legal)_[a-z0-9_]+/g), null, lang);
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
    for (const code of ["prc_hicp_minr", "une_rt_m", "namq_10_gdp", "CC BY 4.0", "The World Bank: Global Economic Monitor", "ILOSTAT"]) {
      assert.ok(src.includes(code), code);
    }
    // Дата получения — по времени сборки ответа (10 января 2027 г. по UTC).
    const got = sp(await page.locator(".mg-got").innerText());
    assert.equal(got, sp(tr("mg_got").replace("{d}", new Intl.DateTimeFormat("ru", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(REAL.at * 1000))));
    const links = page.locator(".mg-links a");
    assert.deepEqual((await links.allInnerTexts()).map(sp),
      ["OECD Data Explorer", "Eurostat", "The World Bank: Global Economic Monitor", "ILOSTAT (ILO)", "CC BY 4.0", "Natural Earth"]);
    await links.nth(4).click();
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

  test("поиск страны словами: Enter — глобус поворачивается к ней и приближает; нет такой — так и сказано", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    const cv = page.locator("canvas.mg-globe");
    const find = page.locator(".mg-find input");
    assert.equal(await find.getAttribute("placeholder"), tr("mg_find"));
    assert.equal(await page.locator(".mg-find button").innerText(), tr("mg_find_go"));
    // Поиск — над глобусом.
    assert.ok((await find.boundingBox())!.y < (await cv.boundingBox())!.y);
    /** Доля пикселей цвета страны в середине круга (±25 % радиуса). */
    const share = (rgb: [number, number, number]) => cv.evaluate((c: HTMLCanvasElement, col: number[]) => {
      const R = (c.width / 2) * 0.96;
      const s = Math.round(R * 0.25);
      const d = c.getContext("2d")!.getImageData(c.width / 2 - s, c.height / 2 - s, 2 * s, 2 * s).data;
      let n = 0;
      for (let k = 0; k < d.length; k += 4) if (Math.abs(d[k]! - col[0]!) + Math.abs(d[k + 1]! - col[1]!) + Math.abs(d[k + 2]! - col[2]!) < 30) n++;
      return n / (d.length / 4);
    }, rgb);
    const RED: [number, number, number] = [0xef, 0x44, 0x44];
    const GREEN: [number, number, number] = [0x22, 0xc5, 0x5e];
    assert.ok(await share(RED) < 0.3);
    // Без регистра, Enter: карточка Германии, глобус повёрнут к ней и приближен.
    await find.fill("германия");
    await find.press("Enter");
    await page.locator(".mg-head", { hasText: NAME("DE") }).waitFor();
    assert.equal(await find.inputValue(), NAME("DE"));
    assert.match(await cv.getAttribute("class") ?? "", /zoomed/);
    await page.waitForTimeout(100);
    assert.ok(await share(RED) > 0.5, `Германия в середине: ${await share(RED)}`);
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), "BODY"); // клавиатура телефона закрыта
    // Привычное название, кнопка «Найти»: Боливия (зелёная).
    await find.fill("боливия");
    await page.locator(".mg-find button").click();
    await page.locator(".mg-head", { hasText: NAME("BO") }).waitFor();
    await page.waitForTimeout(100);
    assert.ok(await share(GREEN) > 0.5, `Боливия в середине: ${await share(GREEN)}`);
    // Та же страна ещё раз — снова выбрана, а не снята.
    await find.press("Enter");
    await page.locator(".mg-head", { hasText: NAME("BO") }).waitFor();
    // «Англия» — нет в списке названий, но так её ищут.
    await find.fill("Англия");
    await find.press("Enter");
    await page.locator(".mg-head", { hasText: NAME("GB") }).waitFor();
    // Нет такой — сказано, выбор не сбит; правка поля убирает надпись.
    await find.fill("Атлантида");
    await find.press("Enter");
    assert.equal(sp(await page.locator(".mg-find-miss").innerText()), sp(tr("mg_find_none")));
    assert.equal(await find.getAttribute("aria-invalid"), "true");
    assert.ok(sp(await page.locator(".mg-head").innerText()).includes(NAME("GB")));
    await find.fill("Атлантид");
    assert.equal(await page.locator(".mg-find-miss").count(), 0);
    // Пустой поиск — ничего не происходит.
    await find.fill("");
    await find.press("Enter");
    assert.equal(await page.locator(".mg-find-miss").count(), 0);
    // Подсказки — названия стран на языке человека.
    const opts = await page.locator("#mg-names option").evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).value));
    assert.ok(opts.includes(NAME("DE")) && opts.includes(NAME("BO")) && opts.length > 150, String(opts.length));
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("холст на миг схлопнулся (Telegram сжал окно, пока закрывалась клавиатура) — глобус рисуется снова, без ошибок", async () => {
    const { ctx, page, errors } = await open({ motion: true });
    await ready(page);
    const find = page.locator(".mg-find input");
    await find.fill("Азербайджан");
    await find.press("Enter");
    await page.locator(".mg-head", { hasText: NAME("AZ") }).waitFor();
    const cv = page.locator("canvas.mg-globe");
    const painted = () => cv.evaluate((c: HTMLCanvasElement) => {
      if (!c.width || !c.height) return 0;
      const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
      let n = 0;
      for (let k = 3; k < d.length; k += 4) if (d[k]) n++;
      return n / (d.length / 4);
    });
    // Окно на миг сжалось: холст — нулевой ширины, потом вернулся.
    await cv.evaluate((c: HTMLCanvasElement) => { c.style.width = "0px"; });
    await page.waitForTimeout(300);
    await cv.evaluate((c: HTMLCanvasElement) => { c.style.width = ""; });
    await page.waitForTimeout(500);
    assert.ok(await painted() > 0.5, String(await painted()));
    // Совсем низкое окно (клавиатура заняла почти всё) — глобус не меньше 200px.
    await page.setViewportSize({ width: 360, height: 120 });
    await page.waitForTimeout(200);
    assert.ok((await cv.boundingBox())!.width >= 199, String((await cv.boundingBox())!.width));
    await page.setViewportSize({ width: 360, height: 780 });
    await page.waitForTimeout(500);
    assert.ok(await painted() > 0.5);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("поиск на другом языке и по-английски; страна без контура на глобусе — только карточка", async () => {
    const { ctx, page, errors } = await open({ lang: "de" });
    await ready(page);
    const find = page.locator(".mg-find input");
    for (const [q, iso2] of [["Deutschland", "DE"], ["germany", "DE"], ["USA", "US"], ["Turkey", "TR"]] as const) {
      await find.fill(q);
      await find.press("Enter");
      await page.locator(".mg-head", { hasText: NAME(iso2, "de") }).waitFor();
    }
    // Монако на глобусе 1:110 млн не нарисовано: карточка есть, ошибок нет.
    await find.fill("Monaco");
    await find.press("Enter");
    await page.locator(".mg-head", { hasText: NAME("MC", "de") }).waitFor();
    assert.equal(sp(await page.locator(".mg-none").innerText()), sp(tr("mg_none", "de")));
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("экраны ×1, ×2, ×3: кнопки приближения и страны — не меньше 32 px", async () => {
    for (const dpr of [1, 2, 3]) {
      const { ctx, page, errors } = await open({ dpr });
      await ready(page);
      const small = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>(".mg-zoom button, .mg-chips .chip, .mg-find input, .mg-find button")]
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

  test("картинка в настоящих пикселях на ×1–×4 (×4 рисуется как ×3), цвета стран — те же, что в легенде", async () => {
    for (const dpr of [1, 2, 3, 4]) {
      const { ctx, page, errors } = await open({ dpr });
      await ready(page);
      const cv = page.locator("canvas.mg-globe");
      // Первый кадр нарисован: в центре круга — не пусто.
      await page.waitForFunction(() => {
        const c = document.querySelector<HTMLCanvasElement>("canvas.mg-globe")!;
        return c.width > 0 && c.getContext("2d")!.getImageData(c.width / 2, c.height / 2, 1, 1).data[3]! > 0;
      });
      const got = await cv.evaluate((c: HTMLCanvasElement) => {
        const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
        const near = (r: number, g: number, b: number) => {
          let n = 0;
          for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i]! - r) + Math.abs(d[i + 1]! - g) + Math.abs(d[i + 2]! - b) < 12) n++;
          return n;
        };
        return { w: c.width, h: c.height, css: c.clientWidth, g: near(0x22, 0xc5, 0x5e), y: near(0xea, 0xb3, 0x08), r: near(0xef, 0x44, 0x44) };
      });
      const k = Math.min(3, dpr);
      // Холст — пиксель в пиксель экрана: не размыт растягиванием и не раздут.
      assert.equal(got.w, Math.round(got.css * k), `×${dpr}`);
      assert.equal(got.h, got.w, `×${dpr}`);
      // Европа и Африка в начальном виде: Франция — зелёная, Германия — красная, Италия — жёлтая.
      for (const c of ["g", "y", "r"] as const) assert.ok(got[c] > 50 * k * k, `×${dpr} ${c}: ${got[c]}`);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("глобус стоит — кадры не рисуются (батарея); тронули — рисуются", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    await page.waitForTimeout(500);
    const count = () => page.evaluate(() => (window as unknown as { fills: number }).fills);
    await page.evaluate(() => {
      const w = window as unknown as { fills: number };
      w.fills = 0;
      const proto = CanvasRenderingContext2D.prototype as unknown as { fill: (...a: unknown[]) => void };
      const fill = proto.fill;
      proto.fill = function (this: unknown, ...a: unknown[]) { w.fills++; fill.apply(this, a); };
    });
    await page.waitForTimeout(1000);
    assert.equal(await count(), 0);
    await page.locator(".mg-zoom button").first().click();
    await page.waitForFunction(() => (window as unknown as { fills: number }).fills > 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("слабый телефон (процессор в 4 раза медленнее, экран ×3): глобус крутится плавно", async () => {
    // Замер 31.12.2026: ×4 — 30 кадров (потолок), ×6 — 27, ×8 — 23.
    const { ctx, page, errors } = await open({ motion: true, dpr: 3, realClock: true });
    await ready(page);
    const cdp = await ctx.newCDPSession(page);
    await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
    await page.evaluate(() => {
      const w = window as unknown as { frames: number };
      w.frames = 0;
      const proto = CanvasRenderingContext2D.prototype as unknown as { clearRect: (...a: unknown[]) => void };
      const clear = proto.clearRect;
      proto.clearRect = function (this: unknown, ...a: unknown[]) { w.frames++; clear.apply(this, a); };
    });
    // Глобус сам поедет через IDLE после касания (касаний не было — сразу).
    await page.waitForTimeout(3000);
    const fps = (await page.evaluate(() => (window as unknown as { frames: number }).frames)) / 3;
    await cdp.send("Emulation.setCPUThrottlingRate", { rate: 1 });
    // Сам по себе — не чаще 30 кадров (батарея), но и не реже 20 (плавно).
    assert.ok(fps >= 20 && fps <= 31, `кадров в секунду: ${fps.toFixed(1)}`);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("приближение: подписи стран не налезают друг на друга, выбранная страна подписана", async () => {
    const { ctx, page, errors } = await open({ width: 390 });
    await ready(page);
    await page.locator(".mg-chips .chip", { hasText: NAME("BE") }).click();   // мелкая, в тесной Европе
    await page.evaluate(() => {
      const w = window as unknown as { texts: [string, number, number, number][] };
      w.texts = [];
      const proto = CanvasRenderingContext2D.prototype as unknown as {
        fillText: (t: string, x: number, y: number) => void; measureText: (t: string) => TextMetrics };
      const fillText = proto.fillText;
      proto.fillText = function (this: CanvasRenderingContext2D, t: string, x: number, y: number) {
        w.texts.push([t, x, y, this.measureText(t).width]);
        fillText.call(this, t, x, y);
      };
    });
    const zoom = page.locator(".mg-zoom button").first();
    await zoom.click();
    await zoom.click();
    await page.waitForFunction(() => (window as unknown as { texts: unknown[] }).texts.length > 0);
    await page.waitForTimeout(400);
    const last = await page.evaluate(() => {
      const t = (window as unknown as { texts: [string, number, number, number][] }).texts;
      // Подписи последнего кадра: с конца до повтора первой.
      const out: [string, number, number, number][] = [];
      for (let i = t.length - 1; i >= 0 && !out.some((x) => x[0] === t[i]![0]); i--) out.unshift(t[i]!);
      return out;
    });
    assert.ok(last.length >= 8, String(last.length));
    assert.ok(last.some(([t]) => t === NAME("BE")), "выбранная Бельгия без подписи");
    const hits: string[] = [];
    for (let i = 0; i < last.length; i++) {
      for (let j = i + 1; j < last.length; j++) {
        const [a, ax, ay, aw] = last[i]!;
        const [b, bx, by, bw] = last[j]!;
        if (Math.abs(ax - bx) < (aw + bw) / 2 && Math.abs(ay - by) < 14) hits.push(`${a} × ${b}`);
      }
    }
    assert.deepEqual(hits, []);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("телефон боком: глобус помещается по высоте окна, ничего не вылезает", async () => {
    const { ctx, page, errors } = await open({ width: 844, height: 390 });
    await ready(page);
    const h = await page.locator("canvas.mg-globe").evaluate((el) => el.getBoundingClientRect().height);
    assert.ok(h <= 390 * 0.75, String(h));
    assert.deepEqual(await overflow(page), []);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сервер молчит: копия с телефона — с пометкой даты; старше 30 дней — не показывается и стирается", async () => {
    const copy = (v: unknown, agoMs: number) => ({ "wt-macro-v1": JSON.stringify({ all: { at: T * 1000 - agoMs, v } }) });
    let o = await open({ replies: ['{"ok":false}'], store: copy(REAL, 5 * 86_400_000) });
    await ready(o.page);
    const note = o.page.locator(".lq-stale[role=status]");
    await note.waitFor({ timeout: 15_000 });
    assert.ok(sp(await note.innerText()).startsWith(sp(tr("mg_old").split("{d}")[0]!)));
    assert.deepEqual(o.errors, []);
    await o.ctx.close();
    // Записана давно — или записана недавно, но сам ответ старше месяца.
    for (const store of [copy(REAL, 31 * 86_400_000), copy({ ...REAL, at: REAL.at - 31 * 86_400 }, 60_000)]) {
      o = await open({ replies: ['{"ok":false}'], store });
      await o.page.getByText(tr("mg_err")).waitFor({ timeout: 15_000 });
      assert.equal(await o.page.evaluate(() => localStorage.getItem("wt-macro-v1")), null);
      await o.ctx.close();
    }
    // Свежий ответ сервера — без пометки.
    o = await open();
    await ready(o.page);
    assert.equal(await o.page.locator(".lq-stale").count(), 0);
    await o.ctx.close();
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
