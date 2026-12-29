/*
 * Календарь в настоящем браузере: npm run test:e2e.
 *
 * Тест поднимает собранное приложение (html/) на случайном порту, подменяет
 * ответ сервера образцом (tests/fixtures/calendar.json — сборка wt_calendar
 * из выдуманных источников), закрывает сеть наружу и проверяет то, что видит
 * человек: шапку «ближайшее важное», ленту по дням, фильтры, объяснение с
 * источником ведомства, отсутствие убранного (ForexFactory, Nasdaq, отчёты
 * компаний, Binance, листинги OKX и Bybit, Банк Англии, опционы, разлоки),
 * открытый календарь без Премиума, сбой сервера и копию на устройстве,
 * 16 языков, ширины 320–1280, арабский, контрастность.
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

interface Ev { k: string; t: number; imp: string; m?: string; src?: string; title?: string; day?: boolean; cc?: string }
const REAL = JSON.parse(await readFile(new URL("../fixtures/calendar.json", import.meta.url), "utf8")) as {
  ok: true; at: number; items: Ev[]; now: number;
};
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
  /** Ответы /api/calendar по очереди (последний — дальше всегда). */
  replies?: unknown[];
  store?: Record<string, string>;
  forcedColors?: boolean;
  /** План из bootstrap: по умолчанию Премиум. */
  plan?: string;
}
interface Opened { ctx: BrowserContext; page: Page; errors: string[]; external: string[] }

async function open(o: Opts = {}): Promise<Opened> {
  const lang = o.lang ?? "ru";
  const ctx = await browser.newContext({
    viewport: { width: o.width ?? 360, height: 780 }, locale: lang === "ar" ? "ar" : "ru-RU", timezoneId: "UTC",
    forcedColors: o.forcedColors ? "active" : "none",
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
  await ctx.route(`${base}/api/calendar`, async (r) => {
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
  await page.locator(".burger").click();
  await page.locator(".drawer-row", { hasText: tr("cal_title", lang) }).evaluate((el: HTMLElement) => el.click());
  return { ctx, page, errors, external };
}

const ready = (page: Page) => page.locator(".cal-day").first().waitFor({ timeout: 15_000 });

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

describe("Календарь", () => {
  test("шапка, лента по дням, источники; убранного нет", async () => {
    const { ctx, page, errors, external } = await open();
    await ready(page);
    // Ближайшее важное на час — CPI 13.01 в 13:30 UTC.
    const hero = sp(await page.locator(".cal-hero b").innerText());
    assert.equal(hero, tr("cal_m_cpi"));
    // Лента: будущие события по умолчанию — без прошедшей недели.
    const next = REAL.items.filter((e) => e.t + (e.day ? 86400 : 3600) >= T);
    assert.equal(await page.locator(".cal-item").count(), next.length);
    const body = await page.locator(".sheet").innerText();
    // Ни ForexFactory, ни Nasdaq, ни отчётов компаний, ни Binance; ни листингов
    // бирж, ни Банка Англии, ни опционов, ни разлоков (нет разрешения на показ).
    assert.doesNotMatch(body, /ForexFactory|Nasdaq|Binance|OKX|Bybit|Банк Англии|Bank of England|Британия|🇬🇧/);
    // Фильтр — все и страны ленты (только макро: ни экспираций, ни листингов, ни разлоков).
    const chips = (await page.locator(".op-exps .chip[role=tab]").allInnerTexts()).map(sp);
    assert.equal(chips[0], tr("cal_f_all"));
    assert.deepEqual(chips.slice(1).map((c) => c.split(" ").slice(1).join(" ")),
      ["usd", "eur", "jpy", "cad", "aud", "chf"].map((c) => tr(`cal_cc_${c}`)));
    assert.doesNotMatch(body, /CME|Экспирац/);
    assert.equal(await page.locator(".cal-x-go, .cal-ex, img").count(), 0);
    assert.equal(sp(await page.locator(".lq-src").innerText()), sp(tr("cal_src")));
    assert.match(body, /Банк Японии|ЕЦБ|BLS/);
    // Наружу — только скрипт самого Telegram (он есть в каждой мини-аппке).
    assert.deepEqual(external.filter((u) => !u.startsWith("https://telegram.org/")), []);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("объяснение называет ведомство; ссылок наружу нет", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    const cpi = page.locator(".cal-item", { hasText: tr("cal_m_cpi") }).first();
    await cpi.locator(".cal-row").click();
    const x = sp(await cpi.locator(".cal-x").innerText());
    assert.ok(x.includes(sp(tr("cal_x_cpi"))), x);
    assert.ok(x.includes(sp(tr("cal_src_one").replace("{x}", "BLS"))), x);
    // Банк Японии — событие дня: без времени в строке.
    const boj = page.locator(".cal-item", { hasText: "🇯🇵" }).first();
    assert.equal(sp(await boj.locator(".cal-time").innerText()), "");
    await boj.locator(".cal-row").click();
    assert.ok(sp(await boj.locator(".cal-x").innerText()).includes("Bank of Japan"));
    // Прошедшая неделя — по кнопке: там только данные ведомств.
    await page.locator(".cal-past").click();
    assert.equal(await page.locator(".cal-row.past").count(), REAL.items.filter((e) => e.t + (e.day ? 86400 : 3600) < T).length);
    assert.equal(await page.locator(".sheet a, .cal-x-go").count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("фильтры: по странам (ФРС — США), только важное", async () => {
    const { ctx, page, errors } = await open();
    await ready(page);
    const count = () => page.locator(".cal-item").count();
    const all = await count();
    const next = REAL.items.filter((e) => e.t + (e.day ? 86400 : 3600) >= T);
    let sum = 0;
    for (const cc of ["usd", "eur", "jpy", "cad", "aud", "chf"]) {
      await page.locator(".chip", { hasText: tr(`cal_cc_${cc}`) }).first().click();
      const n = await count();
      const want = next.filter((e) => (e.k === "fomc" ? "USD" : e.cc) === cc.toUpperCase()).length;
      assert.equal(n, want, cc);
      sum += n;
    }
    assert.equal(sum, all);
    await page.locator(".chip", { hasText: tr("cal_f_all") }).first().click();
    await page.locator(".chip", { hasText: tr("cal_only_high") }).first().click();
    const high = await page.locator(".cal-row").evaluateAll((els) => els.every((el) => el.classList.contains("hi")));
    assert.ok(high);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("без Премиума календарь открыт: в меню без замка, экран — не замок", async () => {
    const { ctx, page, errors } = await open({ plan: "free" });
    await ready(page);
    assert.equal(await page.locator(".sheet .cal-hero").count(), 1);
    assert.equal(sp(await page.locator(".cal-hero b").innerText()), tr("cal_m_cpi"));
    assert.equal(await page.locator(".sheet").getByText(tr("lk_title")).count(), 0);
    // Под календарём — замок вкладки: человек и правда без Премиума.
    assert.ok(await page.locator(".body").getByText(tr("lk_title")).count() > 0);
    // В меню замок — у платных разделов, у календаря — нет.
    await page.locator(".burger").evaluate((el: HTMLElement) => el.click());
    const row = page.locator(".drawer-row", { hasText: tr("cal_title") });
    assert.equal(await row.locator(".drawer-lock").count(), 0);
    assert.ok(await page.locator(".drawer-row .drawer-lock").count() > 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сбой сервера — понятное «нет данных»; копия на устройстве — сразу", async () => {
    {
      const { ctx, page, errors } = await open({ replies: ['{"ok":false}'] });
      // Сервер ответил «нет» дважды (второй — повтор) — вместо ленты понятный текст.
      await page.getByText(tr("cal_err")).waitFor({ timeout: 15_000 });
      assert.equal(await page.locator(".cal-day").count(), 0);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
    {
      // Копия старого вида (v1, с ForexFactory) — не показывается и не мешает.
      const old = JSON.stringify({ all: { at: T * 1000, v: { ok: true, at: T, items: [{ k: "earn", t: T + 3600, imp: "high", sym: "COIN" }] } } });
      const good = JSON.stringify({ all: { at: T * 1000, v: REAL } });
      const { ctx, page, errors } = await open({ replies: ['{"ok":false}'], store: { "wt-calendar-v1": old, "wt-calendar-v2": good } });
      await ready(page);
      assert.equal(sp(await page.locator(".cal-hero b").innerText()), tr("cal_m_cpi"));
      assert.doesNotMatch(await page.locator(".sheet").innerText(), /COIN/);
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("16 языков: тексты свои, ничего не вылезает; арабский — справа налево", async () => {
    for (const lang of LANGS) {
      const { ctx, page, errors } = await open({ lang });
      await ready(page);
      assert.equal(sp(await page.locator(".cal-hero b").innerText()), sp(tr("cal_m_cpi", lang)), lang);
      assert.equal(sp(await page.locator(".lq-src").innerText()), sp(tr("cal_src", lang)), lang);
      assert.deepEqual(await overflow(page), [], lang);
      if (lang === "ar") assert.equal(await page.evaluate(() => document.documentElement.dir), "rtl");
      assert.deepEqual(errors, [], lang);
      await ctx.close();
    }
  });

  test("ширины 320–1280 и высокая контрастность", async () => {
    for (const width of [320, 375, 768, 1280]) {
      const { ctx, page, errors } = await open({ width });
      await ready(page);
      assert.deepEqual(await overflow(page), [], String(width));
      assert.deepEqual(errors, []);
      await ctx.close();
    }
    const { ctx, page, errors } = await open({ forcedColors: true });
    await ready(page);
    assert.ok(await page.locator(".cal-imp.high").first().isVisible());
    assert.deepEqual(errors, []);
    await ctx.close();
  });
});
