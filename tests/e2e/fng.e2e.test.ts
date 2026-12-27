/*
 * «Страх и жадность» в настоящем браузере: npm run test:e2e.
 *
 * Тест поднимает собранное приложение (html/) на случайном порту, подменяет
 * ответ сервера образцом (tests/fixtures/fng.json — сборка wt_fng из
 * выдуманных источников), закрывает сеть наружу и проверяет то, что видит
 * человек: индекс и зону, источники рядом с цифрами (условие alternative.me),
 * «≈» у досчитанной цены, график пальцем и с клавиатуры, таблицу, сбои
 * сервера и старый ответ на устройстве, 16 языков, ширины 320–1280, арабский,
 * высокую контрастность.
 */
import { after, before, describe, test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium, type Browser, type BrowserContext, type Page } from "playwright";

const HTML = fileURLToPath(new URL("../../html/", import.meta.url));
const TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
  ".png": "image/png", ".webp": "image/webp", ".json": "application/json", ".ttf": "font/ttf", ".ico": "image/x-icon",
};

type Day = [number, number, number, number];
const REAL = JSON.parse(await readFile(new URL("../fixtures/fng.json", import.meta.url), "utf8")) as {
  ok: true; days: Day[]; at: number; now: number;
};
const T = REAL.now;
const I18N = JSON.parse(await readFile(new URL("../../tools/i18n.json", import.meta.url), "utf8")) as Record<string, Record<string, string>>;
const LANGS = ["ar", "de", "en", "es", "fr", "hi", "id", "ja", "ko", "pl", "pt", "ru", "tr", "uk", "vi", "zh"];
const sp = (s: string | null) => (s ?? "").replace(/[⁦-⁩]/g, "").replace(/[\s  ]+/g, " ").trim();
const last = REAL.days[REAL.days.length - 1]!;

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
  height?: number;
  /** Ответ /api/fng; replies — по очереди (последний — дальше всегда). */
  reply?: unknown;
  replies?: unknown[];
  store?: Record<string, string>;
  forcedColors?: boolean;
  /** Плотность пикселей экрана (×1, ×2, ×3). */
  scale?: number;
  /** Часы телефона, unix с (по умолчанию — «сейчас» образца). */
  clock?: number;
}
interface Opened { ctx: BrowserContext; page: Page; errors: string[]; asked: () => number }

async function open(o: Opts = {}): Promise<Opened> {
  const lang = o.lang ?? "ru";
  const ctx = await browser.newContext({
    viewport: { width: o.width ?? 360, height: o.height ?? 780 }, deviceScaleFactor: o.scale ?? 1, locale: lang === "ar" ? "ar" : "ru-RU", timezoneId: "UTC",
    forcedColors: o.forcedColors ? "active" : "none",
  });
  const page = await ctx.newPage();
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  await page.clock.setFixedTime((o.clock ?? T) * 1000);
  await ctx.route((url) => !url.href.startsWith(base), (r) => r.abort());
  await ctx.route(`${base}/api/**`, (r) => r.fulfill({ contentType: "application/json", body: '{"ok":false}' }));
  let n = 0;
  const replies = o.replies ?? [o.reply ?? REAL];
  await ctx.route(`${base}/api/fng`, async (r) => {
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
  await page.goto(`${base}/`);
  await page.evaluate(() => document.fonts.ready);
  await page.locator(".burger").click();
  await page.locator(".drawer-row", { hasText: I18N["fg_title"]![lang]! }).evaluate((el: HTMLElement) => el.click());
  return { ctx, page, errors, asked: () => n };
}

/** Ничего не вылезает за край экрана (таблица и переключатели листаются сами). */
function overflow(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const out: string[] = [];
    const W = document.documentElement.clientWidth;
    if (document.scrollingElement!.scrollWidth > W + 1) out.push(`страница шире экрана: ${document.scrollingElement!.scrollWidth} > ${W}`);
    for (const el of document.querySelectorAll<HTMLElement>(".sheet *")) {
      const r = el.getBoundingClientRect();
      if (!r.width || el.closest(".fg-tbl-w, .chips, .seg")) continue;
      if (r.left < -0.5 || r.right > W + 0.5) out.push(`${el.tagName}.${el.className} «${(el.textContent ?? "").slice(0, 40)}» ${r.left.toFixed(0)}–${r.right.toFixed(0)}`);
    }
    return out.slice(0, 8);
  });
}

const ready = (page: Page) => page.locator(".fg-hero").waitFor();
const zoneKey = (v: number) => (v <= 25 ? "fg_z0" : v <= 46 ? "fg_z1" : v <= 54 ? "fg_z2" : v <= 75 ? "fg_z3" : "fg_z4");
const fmtDay = (ts: number, lang = "ru") =>
  new Intl.DateTimeFormat(lang, { timeZone: "UTC", day: "numeric", month: "long", year: "numeric" }).format(new Date(ts * 1000));

describe("Страх и жадность", () => {
  test("индекс, зона, дата, цена и оба источника рядом с цифрами", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    assert.equal(sp(await page.locator(".fg-val").innerText()), String(last[1]));
    assert.equal(sp(await page.locator(".fg-zone").innerText()), I18N[zoneKey(last[1])]!["ru"]);
    const date = sp(await page.locator(".fg-date").innerText());
    assert.ok(date.startsWith(sp(fmtDay(last[0]))), date);
    assert.match(date, /BTC \$/);
    assert.doesNotMatch(date, /≈/); // цена сегодня — точная
    // Условие alternative.me — ссылка на них прямо под индексом; цена — mempool.space.
    const by = page.locator(".fg-by");
    assert.ok(sp(await by.innerText()).startsWith(sp(I18N["fg_by"]!["ru"]!)));
    const links = await by.locator("a").evaluateAll((els) => els.map((a) => [a.textContent, a.getAttribute("href")]));
    assert.deepEqual(links, [["alternative.me", "https://alternative.me/crypto/fear-and-greed-index/"], ["mempool.space", "https://mempool.space/"]]);
    assert.equal(sp(await page.locator(".lq-src").innerText()), sp(I18N["fg_src"]!["ru"]!));
    // Никаких следов прежнего источника цены.
    assert.doesNotMatch(await page.locator("body").innerText(), /Binance|Coinbase/);
    // День назад, неделю, месяц — по порядку дней.
    const cmp = (await page.locator(".fg-cmp-c b").allInnerTexts()).map(sp);
    assert.deepEqual(cmp, [1, 7, 30].map((k) => String(REAL.days[REAL.days.length - 1 - k]![1])));
    // Подсказка «?» — у каждого раздела экрана, и каждая открывается своим текстом.
    const sects = page.locator(".screen:has(.fg-hero) .sect");
    const total = await sects.count();
    assert.equal(total, 9);
    assert.equal(await page.locator(".screen:has(.fg-hero) .sect .sect-q").count(), total);
    const helps = ["fg_q_zones", "fg_q_chart", "fg_q_dist", "fg_q_st", "fi_q_what", "fi_q_edge", "fi_q_fwd", "fi_q_dca", "fi_q_sim"];
    for (let i = 0; i < total; i++) {
      const q = sects.nth(i).locator(".sect-q");
      await q.click();
      assert.equal(await q.getAttribute("aria-expanded"), "true");
      const id = await q.getAttribute("aria-controls");
      const text = sp(await page.locator(`[id="${id}"]`).innerText());
      assert.ok(text.includes(sp(I18N[helps[i]!]!["ru"]!)), helps[i]!);
    }
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("график пальцем: день, зона, цена; досчитанная цена — со знаком ≈ и пояснением", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    const chart = page.locator(".fg-plot .fg-svg");
    await chart.scrollIntoViewIfNeeded();
    const box = (await chart.boundingBox())!;
    // Начало истории (вся история — по умолчанию): цена там по недельным точкам.
    // Середина досчитанной недели: соседние дни тоже досчитаны — промах пальца на день не важен.
    const est = REAL.days.findIndex((_, i) => REAL.days.slice(i - 2, i + 3).length === 5
      && REAL.days.slice(i - 2, i + 3).every((d) => d[3] & 1));
    const x = box.x + (est / (REAL.days.length - 1)) * (box.width - 54) + 1; // график в пикселях: справа 54 px под подписи
    await page.mouse.move(x, box.y + 40);
    const pop = page.locator(".fg-pop");
    await pop.waitFor();
    assert.match(sp(await pop.innerText()), /BTC ≈ \$/);
    // Пояснение под графиком — с датой, до которой цена досчитана.
    const until = REAL.days.filter((d) => d[3] & 1).at(-1)![0] + 86_400;
    assert.equal(sp(await page.locator(".fg-est").innerText()), sp(I18N["fg_est"]!["ru"]!.replace("{d}", fmtDay(until))));
    // Короткое окно без досчитанных дней — без пояснения.
    await page.locator(".seg button", { hasText: I18N["fg_r30"]!["ru"]! }).first().click();
    assert.equal(await page.locator(".fg-est").count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("клавиатура: стрелки — день, Shift — неделя, Home/End — края, Esc — убрать", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    const plot = page.locator(".fg-plot.fg-keys");
    assert.equal(await plot.getAttribute("aria-label"), I18N["ef_keys"]!["ru"]);
    await plot.focus();
    await page.keyboard.press("ArrowLeft");
    const pop = page.locator(".fg-pop small").first();
    assert.equal(sp(await pop.innerText()), sp(fmtDay(last[0])));
    await page.keyboard.press("ArrowLeft");
    assert.equal(sp(await pop.innerText()), sp(fmtDay(last[0] - 86_400)));
    await page.keyboard.press("Shift+ArrowLeft");
    assert.equal(sp(await pop.innerText()), sp(fmtDay(last[0] - 8 * 86_400)));
    await page.keyboard.press("Home");
    assert.equal(sp(await pop.innerText()), sp(fmtDay(REAL.days[0]![0])));
    await page.keyboard.press("End");
    assert.equal(sp(await pop.innerText()), sp(fmtDay(last[0])));
    await page.keyboard.press("Escape");
    assert.equal(await page.locator(".fg-pop").count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сервер ещё без цен: индекс есть, пустой панели цены и выводов о цене нет", async () => {
    const bare = { ...REAL, days: REAL.days.map((d) => [d[0], d[1], 0, d[3] & 2]) };
    const { ctx, page, errors } = await open({ reply: bare });
    await ready(page);
    assert.equal(sp(await page.locator(".fg-val").innerText()), String(last[1]));
    assert.doesNotMatch(sp(await page.locator(".fg-date").innerText()), /BTC/);
    const ticks = (await page.locator(".fg-plot .fg-tick").allTextContents()).map(sp);
    assert.ok(!ticks.some((x) => x.includes("$")), ticks.join(" "));
    assert.equal(await page.locator(".fg-plot .fg-ptl").count(), 1); // только «Индекс страха и жадности»
    assert.equal(await page.locator(".sect", { hasText: I18N["fi_title"]!["ru"]! }).count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("ось цены по-английски и по-немецки — тысячи на месте («$100,000», а не «$100»)", async () => {
    for (const [lang, sep] of [["en", ","], ["de", "."]] as const) {
      const { ctx, page, errors } = await open({ lang });
      await ready(page);
      const ticks = (await page.locator(".fg-plot .fg-tick").allTextContents()).map(sp).filter((x) => x.startsWith("$"));
      assert.ok(ticks.length >= 2, ticks.join(" "));
      for (const x of ticks) {
        const v = Number(x.slice(1).split(sep).join(""));
        assert.ok(v >= 1000, `${lang}: ${x}`); // цены BTC в образце — тысячи долларов
      }
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("цена в окне только за один день — экран не зависает, шкала из одного деления", async () => {
    const one = { ...REAL, days: REAL.days.map((d, i) => [d[0], d[1], i === REAL.days.length - 1 ? d[2] : 0, d[3] & 2]) };
    const { ctx, page, errors } = await open({ reply: one, store: { "wt-fg-range": "30" } });
    await ready(page);
    const ticks = (await page.locator(".fg-plot .fg-tick").allTextContents()).map(sp).filter((x) => x.startsWith("$"));
    assert.equal(ticks.length, 1);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("цена от запасного источника — Hyperliquid назван рядом с mempool.space", async () => {
    const hl = { ...REAL, days: REAL.days.map((d, i) => (i > REAL.days.length - 40 ? [d[0], d[1], d[2], 4] : d)) };
    const { ctx, page, errors } = await open({ reply: hl });
    await ready(page);
    assert.match(sp(await page.locator(".fg-by").innerText()), /mempool\.space, Hyperliquid$/);
    assert.deepEqual(errors, []);
    await ctx.close();
    const o2 = await open();
    await ready(o2.page);
    assert.doesNotMatch(sp(await o2.page.locator(".fg-by").innerText()), /Hyperliquid/);
    await o2.ctx.close();
  });

  test("ответ без цены не держится в памяти: вернулся на экран — цена уже есть", async () => {
    const bare = { ...REAL, days: REAL.days.map((d) => [d[0], d[1], 0, d[3] & 2]) };
    const { ctx, page, errors, asked } = await open({ replies: [bare, REAL] });
    await ready(page);
    assert.doesNotMatch(sp(await page.locator(".fg-date").innerText()), /BTC/);
    const before = asked();
    // Свернул и развернул Telegram — экран спрашивает сервер снова, а не берёт тот же ответ из памяти.
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await page.locator(".fg-date", { hasText: "BTC" }).waitFor();
    assert.ok(asked() > before);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сегодня цены ещё нет — каждый раздел работает: покупки не «×0» и не «$0»", async () => {
    const noToday = { ...REAL, days: REAL.days.map((d, i) => (i === REAL.days.length - 1 ? [d[0], d[1], 0, d[3]] : d)) };
    const { ctx, page, errors } = await open({ reply: noToday });
    await ready(page);
    // Все девять разделов на месте.
    assert.equal(await page.locator(".screen:has(.fg-hero) .sect").count(), 9);
    const dca = (await page.locator(".fi-dca-r").allInnerTexts()).map(sp);
    assert.equal(dca.length, 4);
    for (const row of dca) {
      assert.doesNotMatch(row, /×0(?![,.]\d)/, row); // множитель «×0» — признак обнулённой цены
      assert.doesNotMatch(row, /\$0(?![\d,.])/, row); // «сейчас $0»
    }
    // Что было после и похожие дни — посчитаны, а не пусты.
    assert.ok((await page.locator(".fi-fwd-r b").allInnerTexts()).some((x) => /\d/.test(x)));
    assert.equal(await page.locator(".fi-text", { hasText: I18N["fi_sim_none"]!["ru"]! }).count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("цены только с 2020 (запасная история): покупки и график — с первой цены", async () => {
    const y2020 = Date.UTC(2020, 0, 1) / 1000;
    const late = { ...REAL, days: REAL.days.map((d) => (d[0] < y2020 ? [d[0], d[1], 0, d[3] & 2] : [d[0], d[1], d[2], 4])) };
    const { ctx, page, errors } = await open({ reply: late });
    await ready(page);
    const years = (sp(await page.locator(".fi-years").innerText()).match(/\b20\d\d\b/g) ?? []).map(Number);
    const lastYear = new Date(last[0] * 1000).getUTCFullYear();
    assert.deepEqual(years, Array.from({ length: lastYear - 2020 }, (_, i) => 2020 + i));
    for (const row of (await page.locator(".fi-dca-r").allInnerTexts()).map(sp)) assert.doesNotMatch(row, /×0(?![,.]\d)/, row);
    // График — с первого дня с ценой: подписи времени без 2018–2019, а
    // первая строка таблицы снизу — день не раньше 2020 года.
    const ticks = (await page.locator(".fg-plot .fg-tick").allTextContents()).map(sp);
    assert.ok(ticks.some((x) => /2021|2020/.test(x)), JSON.stringify(ticks));
    assert.ok(!ticks.some((x) => /2018|2019/.test(x)), JSON.stringify(ticks));
    await page.locator(".fg-tbl summary").click();
    const oldest = sp(await page.locator(".fg-tbl tbody tr th").last().innerText());
    assert.match(oldest, /2020/);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сервер знает только сегодняшнюю цену — график не сжимается до одного дня", async () => {
    const one = { ...REAL, days: REAL.days.map((d, i) => [d[0], d[1], i === REAL.days.length - 1 ? 60_000 : 0, d[3] & 2]) };
    const { ctx, page, errors } = await open({ reply: one });
    await ready(page);
    const ticks = (await page.locator(".fg-plot .fg-tick").allTextContents()).map(sp);
    const first = String(new Date(REAL.days[0]![0] * 1000).getUTCFullYear() + 1);
    assert.ok(ticks.some((x) => x.includes(first)), JSON.stringify(ticks)); // вся история индекса на месте
    assert.ok((await page.locator(".fg-plot polyline").count()) > 10);
    // Покупки по дням: цена только за этот год — без пустой строки «С года».
    assert.equal(await page.locator(".fi-years").count(), 0);
    assert.equal(await page.locator(".fi-dca-r").count(), 4);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("день без индекса у alternative.me подписан", async () => {
    const { ctx, page } = await open();
    await ready(page);
    const fill = REAL.days.findIndex((d) => d[3] & 2);
    await page.locator(".fg-plot.fg-keys").focus();
    await page.keyboard.press("Home");
    for (let i = 0; i < fill; i++) await page.keyboard.press("ArrowRight");
    assert.equal(sp(await page.locator(".fg-pop .fg-note").innerText()), I18N["fg_fill"]!["ru"]);
    await ctx.close();
  });

  test("таблица: дни окна цифрами, свежие первыми, ≈ у досчитанных", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    await page.locator(".fg-tbl summary").click();
    const rows = page.locator(".fg-tbl tbody tr");
    await rows.first().waitFor();
    // Вся история — по неделям, от последнего дня.
    assert.equal(await rows.count(), Math.ceil(REAL.days.length / 7));
    const first = (await rows.first().locator("th, td").allInnerTexts()).map(sp);
    assert.equal(first[1], String(last[1]));
    assert.equal(first[2], I18N[zoneKey(last[1])]!["ru"]);
    // «≈» — ровно у тех дней, где цена досчитана.
    const shown: Day[] = [];
    for (let i = REAL.days.length - 1; i >= 0; i -= 7) shown.push(REAL.days[i]!);
    const marks = await rows.evaluateAll((trs) => trs.map((tr) => (tr.textContent ?? "").includes("≈")));
    assert.deepEqual(marks, shown.map((d) => (d[3] & 1) !== 0));
    // Окно в 30 дней — подневно.
    await page.locator(".seg button", { hasText: I18N["fg_r30"]!["ru"]! }).first().click();
    assert.equal(await rows.count(), 30);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сбой сервера — понятная ошибка и повтор; мусор — тоже сбой, а не пустой экран", async () => {
    for (const bad of ['{"ok":false,"error":"no_data"}', "<html>502</html>", JSON.stringify({ ...REAL, days: REAL.days.slice(0, 10) })]) {
      const { ctx, page, errors, asked } = await open({ replies: [bad, bad, REAL] });
      await page.locator(".lq-retry").waitFor();
      assert.equal(await page.locator(".empty", { hasText: I18N["fg_err"]!["ru"]! }).count(), 1);
      const before = asked();
      await page.locator(".lq-retry").click();
      await ready(page);
      assert.ok(asked() > before);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("ответ на устройстве — экран сразу; старый формат (с ценой Binance) не берётся", async () => {
    const saved = { "wt-fng-v2": JSON.stringify({ all: { at: T * 1000 - 60_000, v: REAL } }) };
    const { ctx, page } = await open({ store: saved, reply: "<html>502</html>" });
    await ready(page);
    assert.equal(sp(await page.locator(".fg-val").innerText()), String(last[1]));
    await ctx.close();
    const old = { ok: true, days: REAL.days.map((d) => d.slice(0, 3)), at: REAL.at };
    const o2 = await open({ store: { "wt-fng-v2": JSON.stringify({ all: { at: T * 1000 - 60_000, v: old } }) }, reply: "<html>502</html>" });
    await o2.page.locator(".lq-retry").waitFor();
    await o2.ctx.close();
  });

  test("16 языков, ширины 320–1280, арабский справа налево, высокая контрастность — без вылезаний и ошибок", async () => {
    for (const lang of LANGS) {
      const { ctx, page, errors } = await open({ lang, width: 320 });
      await ready(page);
      assert.equal(sp(await page.locator(".fg-zone").innerText()), I18N[zoneKey(last[1])]![lang]);
      assert.equal(sp(await page.locator(".lq-src").innerText()), sp(I18N["fg_src"]![lang]!));
      assert.ok(sp(await page.locator(".fg-by").innerText()).includes("mempool.space"), lang);
      assert.deepEqual(await overflow(page), [], lang);
      // «выше в 45 % случаев» не обрезана краем карточки.
      const cut = await page.locator(".fi-fwd-r > small").evaluateAll((els) => els.filter((el) => {
        const card = el.closest(".card") ?? el.parentElement!;
        return el.scrollWidth > el.clientWidth + 1 || el.getBoundingClientRect().right > card.getBoundingClientRect().right + 0.5;
      }).map((el) => el.textContent));
      assert.deepEqual(cut, [], lang);
      assert.deepEqual(errors, [], lang);
      await ctx.close();
    }
    for (const width of [360, 414, 768, 1280]) {
      const { ctx, page, errors } = await open({ width, height: width > 800 ? 900 : 780 });
      await ready(page);
      assert.deepEqual(await overflow(page), [], String(width));
      assert.deepEqual(errors, []);
      await ctx.close();
    }
    const { ctx, page, errors } = await open({ forcedColors: true });
    await ready(page);
    // Зоны на шкале видны своими цветами и в высокой контрастности.
    const adj = await page.locator(".fg-gauge").evaluate((el) => getComputedStyle(el).forcedColorAdjust);
    assert.equal(adj, "none");
    assert.deepEqual(errors, []);
    await ctx.close();
  });
  // Ревизия 27.12.2026 — как у доминации, фандинга и рынков.
  test("весь текст экрана читается: контраст не ниже 4,5:1 (WCAG AA), и цвета зон тоже", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    await page.locator(".fg-tbl > summary").click();
    await page.locator(".lq-how > summary").click();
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
        // Подписи внутри графиков — часть рисунка (у них fill, а не color).
        // Выбранный период (белым на синем) проверяется тоже: синий под
        // белым текстом — --blue-on (решение владельца 27.12.2026).
        if (el.closest("svg, [aria-hidden='true']")) continue;
        if (![...el.childNodes].some((n) => n.nodeType === 3 && (n.textContent ?? "").trim())) continue;
        const a = lum(getComputedStyle(el).color.match(/[\d.]+/g)!.map(Number));
        const b = lum(bgOf(el));
        const k = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        if (k < 4.5) out.push(`${el.tagName}.${el.className} «${(el.textContent ?? "").trim().slice(0, 20)}» ${k.toFixed(2)}`);
      }
      return out;
    });
    assert.deepEqual(low, []);
    assert.deepEqual(errors, []);
    await ctx.close();
    // Число и зона окрашены по зоне сегодняшнего дня — каждый из пяти цветов
    // на карточке тоже не ниже 4,5:1.
    for (const v of [12, 35, 50, 65, 90]) {
      const days = REAL.days.map((d, i) => (i === REAL.days.length - 1 ? [d[0], v, d[2], d[3]] : d));
      const o = await open({ reply: { ...REAL, days } });
      await ready(o.page);
      const bad = await o.page.evaluate(() => {
        const lum = (m: number[]) => {
          const f = (x: number) => (x / 255 <= 0.03928 ? x / 255 / 12.92 : ((x / 255 + 0.055) / 1.055) ** 2.4);
          return 0.2126 * f(m[0]!) + 0.7152 * f(m[1]!) + 0.0722 * f(m[2]!);
        };
        // Фон карточки — полупрозрачный градиент: берём его светлый край
        // (rgb 7 14 30) — темнее строже не будет.
        const card = lum([7, 14, 30]);
        return [...document.querySelectorAll<HTMLElement>(".fg-val, .fg-zone")].map((el) => {
          const a = lum(getComputedStyle(el).color.match(/[\d.]+/g)!.map(Number));
          return (Math.max(a, card) + 0.05) / (Math.min(a, card) + 0.05);
        }).filter((k) => k < 4.5).map((k) => k.toFixed(2));
      });
      assert.deepEqual(bad, [], String(v));
      await o.ctx.close();
    }
  });

  test("экраны ×1, ×2, ×3: место для пальца не меньше 40 px, сетка по пикселям, ничего не вылезает", async () => {
    for (const scale of [1, 2, 3]) {
      const { ctx, page, errors } = await open({ width: 360, scale });
      await ready(page);
      await page.waitForTimeout(150);
      assert.equal(await page.evaluate(() => devicePixelRatio), scale);
      // Пальцем, а не стилусом: «Таблица» и «Как читать» — не ниже 40 px,
      // кнопки (сроки, «?») — не меньше 32 × 32 (WCAG 2.5.8 требует 24).
      const small = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>(".fg-scr button, .fg-scr summary")]
        .map((el) => ({ el, b: el.getBoundingClientRect() }))
        // Допуск в полпикселя: дробная раскладка даёт 31,99 вместо 32.
        .filter(({ el, b }) => b.width > 0 && (b.height < (el.tagName === "SUMMARY" ? 39.5 : 31.5) || b.width < 31.5))
        .map(({ el, b }) => `${el.tagName}.${el.className} «${(el.textContent ?? "").trim().slice(0, 14)}» ${b.width.toFixed(0)}×${b.height.toFixed(0)}`));
      assert.deepEqual([...new Set(small)], [], `×${scale}`);
      const grid = await page.locator(".fg-scr svg line.fg-grid").evaluateAll((ls) => [...new Set(ls.map((l) => getComputedStyle(l).shapeRendering))]);
      assert.deepEqual(grid, ["crispedges"]);
      assert.deepEqual(await overflow(page), [], `×${scale}`);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("крупный шрифт (до 200 %, как Android на максимуме): текст переносится, а не вылезает", async () => {
    const { ctx, page, errors } = await open({ width: 360 });
    await ready(page);
    await page.evaluate(() => {
      const els = [...document.querySelectorAll<HTMLElement>(".sheet *")];
      const px = els.map((el) => parseFloat(getComputedStyle(el).fontSize) * 2);
      els.forEach((el, i) => { el.style.fontSize = `${px[i]}px`; });
    });
    await page.waitForTimeout(100);
    assert.deepEqual(await overflow(page), []);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("alternative.me давно не публиковал индекс — экран говорит, сколько дней; свежий — молчит", async () => {
    const old = { ...REAL, days: REAL.days.slice(0, -5) };
    let o = await open({ reply: old });
    await ready(o.page);
    const note = o.page.locator(".lq-stale[role=status]");
    await note.waitFor();
    const n = Math.floor((T - old.days[old.days.length - 1]![0]) / 86_400);
    assert.ok(n > 2, String(n));
    assert.equal(sp(await note.innerText()), sp(I18N["fg_old"]!["ru"]!.replace("{n}", String(n))));
    assert.deepEqual(o.errors, []);
    await o.ctx.close();
    o = await open();
    await ready(o.page);
    await o.page.waitForTimeout(300);
    assert.equal(await o.page.locator(".lq-stale").count(), 0);
    await o.ctx.close();
  });

  test("часы телефона отстают на 10 дней: индекс на месте, ложной пометки о старых данных нет", async () => {
    const { ctx, page, errors } = await open({ clock: T - 10 * 86_400 });
    await ready(page);
    assert.equal(sp(await page.locator(".fg-val").innerText()), String(last[1]));
    assert.equal(await page.locator(".lq-stale").count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сеть не ответила, а копия на телефоне старая — пометка дня; просроченная копия стирается", async () => {
    const old = { ...REAL, days: REAL.days.slice(0, -5) };
    const copy = (v: unknown, agoMs: number) => ({ "wt-fng-v2": JSON.stringify({ all: { at: T * 1000 - agoMs, v } }) });
    let o = await open({ reply: { ok: false }, store: copy(old, 5 * 86_400_000) });
    await ready(o.page);
    await o.page.locator(".lq-stale").waitFor({ timeout: 8000 });
    await o.ctx.close();
    // Копия старше месяца не берётся и не лежит на устройстве.
    o = await open({ reply: { ok: false }, store: copy(REAL, 31 * 86_400_000) });
    await o.page.waitForFunction(() => localStorage.getItem("wt-fng-v2") === null, null, { timeout: 8000 });
    assert.equal(await o.page.locator(".fg-hero").count(), 0);
    await o.ctx.close();
  });
});
