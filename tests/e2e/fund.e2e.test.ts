/*
 * Перекосы фандинга в браузере (npm run test:e2e): только децентрализованные
 * биржи (правило владельца 19.12.2026), строки от сервера проверяются (lib/fund.ts),
 * листание страниц, подпись источника на 16 языках, ничего не обрезано.
 */
import { after, before, test } from "node:test";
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
interface Row { sym: string; ex: string; rate: number; day: number; per: number; oi: number; vol: number; next: number }
const FX = JSON.parse(await readFile(new URL("../fixtures/fund.json", import.meta.url), "utf8")) as {
  now: number; fund: Record<string, Row[]>; fundN: Record<string, number>;
};
const I18N = JSON.parse(await readFile(new URL("../../tools/i18n.json", import.meta.url), "utf8")) as Record<string, Record<string, string>>;
const LANGS = ["ar", "de", "en", "es", "fr", "hi", "id", "ja", "ko", "pl", "pt", "ru", "tr", "uk", "vi", "zh"];
const sp = (s: string | null) => (s ?? "").replace(/[⁦-⁩]/g, "").replace(/[\s  ]+/g, " ").trim();
const tr = (k: string, lang = "ru") => I18N[k]![lang]!;

/** Доска dYdX на три страницы: монеты D0…D44, от крайней ставки. */
const DYDX: Row[] = Array.from({ length: 45 }, (_, i) => {
  const rate = (45 - i) / 1000;
  return { sym: `D${i}`, ex: "dydx", rate, day: rate * 24, per: 24, oi: 2e6, vol: 3e6, next: 0 };
});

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
  dpr?: number;
  forcedColors?: boolean;
  /** Крупный системный шрифт (Android: 130–200 %) — увеличение всего экрана. */
  zoom?: number;
  /** Свои часы браузера (clock.install): время идёт только по runFor. */
  clock?: boolean;
  /** Время в браузере, если не FX.now (часы телефона сбиты). */
  clockAt?: number;
  /** Ответы выгрузки по очереди (последний — дальше); нет — одна выгрузка с fund. */
  boots?: Record<string, unknown>[];
  /** Чего ждать после открытия раздела. */
  wait?: string;
  fund?: Record<string, unknown>;
  fundN?: Record<string, unknown>;
  /** Ответ /api/fund по смещению; нет — {"ok":false}. */
  pages?: Record<string, unknown>;
  /** Ответ поиска /api/fund?q= по запросу; нет — {"ok":false}. */
  finds?: Record<string, unknown>;
}
interface Opened { ctx: BrowserContext; page: Page; errors: string[]; asked: string[] }

async function open(o: Opts = {}): Promise<Opened> {
  const lang = o.lang ?? "ru";
  const ctx = await browser.newContext({ viewport: { width: o.width ?? 360, height: o.height ?? 900 }, timezoneId: "UTC",
    deviceScaleFactor: o.dpr ?? 1, forcedColors: o.forcedColors ? "active" : "none",
    locale: lang === "ar" ? "ar" : "ru-RU" });
  const page = await ctx.newPage();
  const errors: string[] = [];
  const asked: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  if (o.clock) await page.clock.install({ time: (o.clockAt ?? FX.now) * 1000 });
  else await page.clock.setFixedTime((o.clockAt ?? FX.now) * 1000);
  await ctx.route((url) => !url.href.startsWith(base), (r) => r.abort());
  await ctx.route(`${base}/api/**`, (r) => r.fulfill({ contentType: "application/json", body: '{"ok":false}' }));
  const boots = o.boots ?? [{ fund: o.fund ?? FX.fund, fundN: o.fundN ?? FX.fundN }];
  let boot = 0;
  await ctx.route(`${base}/api/bootstrap`, (r) => r.fulfill({ contentType: "application/json", body: JSON.stringify({
    ok: true, live: true, me: { plan: "premium" }, wallets: [], ...boots[Math.min(boot++, boots.length - 1)] }) }));
  await ctx.route(`${base}/api/fund?**`, (r) => {
    const u = new URL(r.request().url());
    const q = u.searchParams.get("q");
    if (q !== null) {
      asked.push(`q:${q}`);
      return r.fulfill({ contentType: "application/json", body: JSON.stringify(o.finds?.[q] ?? { ok: false }) });
    }
    asked.push(`${u.searchParams.get("ex")}:${u.searchParams.get("offset")}`);
    const body = o.pages?.[`${u.searchParams.get("ex")}:${u.searchParams.get("offset")}`] ?? { ok: false };
    return r.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
  });
  await page.addInitScript((l: string) => {
    if (window !== window.top || sessionStorage.getItem("e2e")) return;
    sessionStorage.setItem("e2e", "1");
    localStorage.clear();
    localStorage.setItem("wt-miniapp-v7", JSON.stringify({ state: { lang: l, langPinned: true }, version: 9 }));
  }, lang);
  await page.goto(`${base}/#tgWebAppData=${encodeURIComponent(`user=${encodeURIComponent('{"id":1}')}&hash=x`)}`);
  await page.evaluate(() => document.fonts.ready);
  await page.addStyleTag({ content: "#sp{display:none!important}" });
  if (o.zoom) await page.addStyleTag({ content: `html{zoom:${o.zoom}}` });
  await page.locator(".burger").click();
  await page.locator(".drawer-row", { hasText: tr("ui_tab_funding", lang) }).evaluate((el: HTMLElement) => el.click());
  await page.locator(o.wait ?? ".fund-src").waitFor();
  return { ctx, page, errors, asked };
}

const tabs = (page: Page) => page.locator(".reel [role=tab] > span:not(.v-ic)").allInnerTexts().then((x) => x.map(sp));

test("только Hyperliquid, dYdX и Lighter; источник подписан под досками", async () => {
  const { ctx, page, errors } = await open();
  assert.deepEqual(await tabs(page), ["Hyperliquid", "dYdX", "Lighter"]);
  assert.equal(sp(await page.locator(".fund-src").innerText()), sp(tr("fund_src")));
  const text = await page.locator("body").innerText();
  for (const gone of ["Binance", "Bybit", "OKX", "Orderly", "Aster", "Deribit", "Coinbase", "CoinGecko", "Paradex"]) {
    assert.ok(!text.includes(gone), gone);
  }
  assert.ok((await page.locator(".fund-rows").innerText()).includes("HYPE"));
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("строки от сервера проверяются: чужая биржа и сломанные строки не видны", async () => {
  const good = FX.fund["dydx"]![0]!;
  const { ctx, page, errors } = await open({
    fund: { okx: [{ ...good, ex: "okx", sym: "OKXONLY" }], dydx: [{ ...good, sym: "<b>" }, { ...good, rate: "1" }, good],
      binance: [good], hl: "junk", paradex: [{ x: 1 }] },
    fundN: { dydx: "45", okx: 9 },
  });
  assert.deepEqual(await tabs(page), ["dYdX"]);
  const rows = await page.locator(".fund-rows").innerText();
  assert.ok(rows.includes("BTC"));
  assert.ok(!rows.includes("OKXONLY") && !rows.includes("<b>"));
  assert.equal(await page.locator(".fund-rows > *").count(), 1);
  assert.equal(await page.locator(".pager").count(), 0);  // счётчик-строка — не число
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("листание: вторая страница — запросом, сбой — честное «не удалось»", async () => {
  const page2 = { ok: true, ex: "dydx", total: 45, rows: [...DYDX.slice(20, 40), { ...DYDX[0], sym: "<i>" }] };
  const { ctx, page, errors, asked } = await open({
    fund: { dydx: DYDX.slice(0, 20) }, fundN: { dydx: 45 }, pages: { "dydx:20": page2 },
  });
  assert.equal(sp(await page.locator(".pager span").innerText()), "1 / 3");
  assert.equal(await page.locator(".fund-rows > *").count(), 20);
  await page.locator(".pager button").last().click();
  await page.locator(".pager span", { hasText: "2 / 3" }).waitFor();
  await page.locator(".fund-rows", { hasText: "D20" }).waitFor();
  assert.equal(await page.locator(".fund-rows > *").count(), 20);  // сломанная строка страницы — мимо
  assert.deepEqual(asked, ["dydx:20"]);
  await page.locator(".pager button").last().click();
  await page.locator(".fund-rows", { hasText: tr("fund_fail") }).or(page.getByText(tr("fund_fail"))).first().waitFor();
  assert.deepEqual(asked, ["dydx:20", "dydx:40"]);
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("16 языков на 320 точках: подпись источника на месте, ничего не за краем", async () => {
  for (const lang of LANGS) {
    const { ctx, page, errors } = await open({ lang, width: 320 });
    assert.equal(sp(await page.locator(".fund-src").innerText()), sp(tr("fund_src", lang)), lang);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    assert.equal(wide, false, lang);
    assert.deepEqual(errors, [], lang);
    await ctx.close();
  }
});


/** Что вылезло за край: экран шире окна или элемент раздела шире своей строки. */
async function overflow(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const bad: string[] = [];
    if (document.documentElement.scrollWidth > window.innerWidth + 1) bad.push("страница шире окна");
    const box = document.querySelector(".sheet .card")?.getBoundingClientRect();
    if (!box) return ["нет карточки"];
    for (const el of document.querySelectorAll<HTMLElement>(".sheet .card *")) {
      if (el.closest(".reel")) continue;  // лента листается сама, её края — за экраном нарочно
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) continue;
      if (r.left < box.left - 1 || r.right > box.right + 1) bad.push(`${el.className || el.tagName}: ${Math.round(r.left)}–${Math.round(r.right)}`);
    }
    return bad.slice(0, 5);
  });
}

test("ширины 320–1280, плотность ×1–×3, крупный шрифт 130–200 %: ничего не за краем", async () => {
  const many = { dydx: DYDX.slice(0, 20).map((r, i) => ({ ...r, sym: `LONGCOIN${i}`, oi: 9.9e12, next: FX.now + 3500 })) };
  for (const [width, dpr, zoom] of [[320, 3, 0], [360, 2, 0], [414, 3, 0], [768, 1, 0], [1280, 1, 0],
    [320, 2, 1.3], [360, 2, 1.6], [360, 3, 2]] as const) {
    const { ctx, page, errors } = await open({ width, dpr, ...(zoom ? { zoom } : {}), fund: many, fundN: { dydx: 45 } });
    // Введённая сумма — строки длиннее: деньги за выплату и в сутки.
    await page.locator(".calc-in input").first().fill("100000");
    await page.locator(".calc-in input").last().fill("100");
    assert.deepEqual(await overflow(page), [], `${width}px ×${dpr} шрифт ${zoom || 1}`);
    assert.deepEqual(errors, []);
    await ctx.close();
  }
});

test("арабский — справа налево, ничего не за краем", async () => {
  const { ctx, page, errors } = await open({ lang: "ar", width: 320 });
  assert.equal(await page.evaluate(() => document.documentElement.dir), "rtl");
  assert.deepEqual(await overflow(page), []);
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("высокая контрастность: сторона перекоса видна не только цветом", async () => {
  const { ctx, page, errors } = await open({ forcedColors: true });
  const vals = await page.locator(".fund-rows .row-val b").allInnerTexts();
  const subs = await page.locator(".fund-rows small.row-sub:first-of-type .fund-sub > i:first-child").allInnerTexts();
  assert.ok(subs.length > 0 && subs.length === vals.length);
  // Сторона — словами («лонги платят» / «шорты платят»), знак — у числа.
  for (const t of subs) assert.ok([tr("fund_longs_pay"), tr("fund_shorts_pay")].map(sp).includes(sp(t)), t);
  assert.ok(vals.length > 0 && vals.every((v) => /^[+\-−]/.test(sp(v))), vals.join());
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("отсчёт до выплаты: идёт; прошла — до следующей; старая строка — без отсчёта", async () => {
  const hype = FX.fund["hl"]![0]!;
  const { ctx, page, errors } = await open({ clock: true, fund: { hl: [
    // Через 1 ч 2 мин — у площадки, что платит раз в восемь часов (у часовой столько не бывает).
    { ...hype, sym: "AHEAD", per: 3, day: hype.rate * 3, next: FX.now + 3725 },
    { ...hype, sym: "PAST", next: FX.now - 600 },     // прошла 10 мин назад, платят каждый час
    { ...hype, sym: "OLD", next: FX.now - 90_000 },  // прошла больше суток назад
  ] } });
  assert.equal(await page.locator(".fund-rows > *").count(), 3);
  const left = async (sym: string) => page.locator(".fund-rows > *", { hasText: sym }).locator(".fund-left").allInnerTexts();
  assert.deepEqual((await left("AHEAD")).map(sp), [sp(tr("fund_in").replace("{t}", `1${tr("unit_hour")} 02${tr("unit_min")}`))]);
  assert.deepEqual((await left("PAST")).map(sp), [sp(tr("fund_in").replace("{t}", "50:00"))]);
  assert.deepEqual(await left("OLD"), []);
  await page.clock.runFor(5_000);
  assert.deepEqual((await left("PAST")).map(sp), [sp(tr("fund_in").replace("{t}", "49:55"))]);
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("медленный сервер: заглушка, сам переспрашивает и показывает доски; молчит минуту — «не удалось» и «ещё раз»", async () => {
  {
    const { ctx, page, errors } = await open({ clock: true, wait: ".fund-wait", boots: [{ fund: {} }, { fund: {} }, { fund: FX.fund, fundN: FX.fundN }] });
    assert.equal(sp(await page.locator(".fund-wait").innerText()), sp(tr("fund_wait")));
    await page.clock.runFor(20_000);
    await page.locator(".fund-src").waitFor();
    assert.deepEqual(await tabs(page), ["Hyperliquid", "dYdX", "Lighter"]);
    assert.deepEqual(errors, []);
    await ctx.close();
  }
  {
    const { ctx, page, errors } = await open({ clock: true, wait: ".fund-wait", boots: [{ fund: {} }] });
    for (let i = 0; i < 8; i++) await page.clock.runFor(20_000);
    await page.getByText(tr("fund_fail")).waitFor();
    assert.equal(await page.locator(".lq-retry").count(), 1);
    assert.equal(await page.locator(".fund-rows").count(), 0);  // ни одной выдуманной строки
    assert.deepEqual(errors, []);
    await ctx.close();
  }
});

test("поломка внутри раздела: исчезает только список, приложение живо", async () => {
  const { ctx, page, errors } = await open({ clock: true });
  // Ломаем отрисовку отсчёта: падает строка внутри FundBody.
  await page.evaluate(() => {
    const pad = String.prototype.padStart;
    String.prototype.padStart = function (...a: [number, string?]) {
      if ((window as unknown as { boom?: boolean }).boom) throw new Error("boom");
      return pad.apply(this, a);
    };
    (window as unknown as { boom?: boolean }).boom = true;
  });
  await page.clock.runFor(2_000);
  await page.locator(".sheet").getByText(tr("fund_fail")).waitFor();
  assert.equal(await page.locator(".fund-rows").count(), 0);
  assert.ok(await page.locator(".sheet").isVisible());  // экран и заголовок на месте
  assert.ok(await page.locator(".dock .tabs").isVisible());
  assert.ok(errors.length === 0 || errors.every((e) => e.includes("boom")), errors.join());
  await ctx.close();
});

test("доступность: вкладки бирж, кнопки страниц и поля суммы подписаны", async () => {
  const { ctx, page, errors } = await open({ fund: { dydx: DYDX.slice(0, 20) }, fundN: { dydx: 45 } });
  const sel = page.locator('.reel [role=tab][aria-selected="true"]');
  assert.equal(await sel.count(), 1);
  assert.equal(await page.locator(".reel").getAttribute("role"), "tablist");
  assert.equal(sp(await page.locator(".reel").getAttribute("aria-label")), sp(tr("fund_title")));
  for (const b of await page.locator(".pager button").all()) assert.ok(await b.getAttribute("aria-label"));
  for (const i of await page.locator(".calc-in input").all()) assert.ok(await i.getAttribute("aria-label"));
  assert.ok(await page.locator(".pager").getAttribute("aria-label"));
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("значки бирж — свои файлы, не CoinGecko, резкие на экране ×3", async () => {
  const { ctx, page, errors } = await open({ dpr: 3 });
  const imgs = page.locator(".reel [role=tab] .v-ic img");
  assert.equal(await imgs.count(), 3);
  // Лента кольцевая, и часть значков — за краем экрана (грузятся лениво):
  // размер файла проверяем отдельной загрузкой, место на экране — у кружка.
  const got = await imgs.evaluateAll((els) => Promise.all(els.map((el) => new Promise<{ src: string; w: number; shown: number }>((ok) => {
    const src = new URL((el as HTMLImageElement).src).pathname;
    const shown = el.parentElement!.getBoundingClientRect().width;
    const probe = new Image();
    const done = () => ok({ src, w: probe.naturalWidth, shown });
    probe.onload = done;
    probe.onerror = done;
    setTimeout(done, 5000);
    probe.src = src;
  }))));
  for (const g of got) {
    assert.match(g.src, /^\/coins\/venues\/[a-z]+\.(png|svg)$/, g.src);
    assert.ok(g.w > 0, `${g.src} не загрузился`);
    // На ×3 нужно втрое больше точек, чем места на экране; вектор — всегда резкий.
    if (g.src.endsWith(".png")) assert.ok(g.w >= g.shown * 3, `${g.src}: ${g.w} точек на ${g.shown}px`);
  }
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("поиск монеты: на всех биржах сразу, запрос — после паузы в наборе, крестик возвращает доску", async () => {
  const hype = FX.fund["hl"]![0]!;
  const btc = FX.fund["dydx"]![0]!;
  const { ctx, page, errors, asked } = await open({ finds: {
    HYPE: { ok: true, q: "HYPE", rows: [hype, { ...hype, ex: "okx", sym: "OKXONLY" }] },
    // Сервер сам снимает «USD»: на «BTCUSD» отвечает монетой BTC.
    BTCUSD: { ok: true, q: "BTC", rows: [{ ...btc, ex: "hl" }, btc] },
  } });
  const box = page.locator(".fund-find input");
  assert.equal(await box.getAttribute("aria-label"), tr("fund_find"));
  await box.pressSequentially("hype", { delay: 40 });
  await page.locator(".fund-rows", { hasText: "HYPE" }).waitFor();
  assert.deepEqual(asked, ["q:HYPE"]);  // не на каждую букву
  assert.equal(await page.locator(".reel").count(), 0);  // вместо доски — найденное
  assert.equal(await page.locator(".fund-rows > *").count(), 1);  // чужая биржа — мимо
  // «btc-usd» — в запрос уходит тикер; строки обеих бирж, у каждой — своя метка.
  await box.fill("btc-usd");
  await page.locator(".fund-rows", { hasText: "dYdX" }).waitFor();
  assert.deepEqual(asked, ["q:HYPE", "q:BTCUSD"]);
  assert.deepEqual((await page.locator(".fund-rows .row-badge").allInnerTexts()).map(sp), ["Hyperliquid", "dYdX"]);
  await page.locator(".fund-find-x").click();
  await page.locator(".reel").waitFor();
  assert.equal(await page.locator(".fund-find-x").count(), 0);
  assert.equal(await box.inputValue(), "");
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("поиск монеты: нет такой — так и написано; сбой — «не удалось» и «ещё раз», без выдуманных строк", async () => {
  const { ctx, page, errors, asked } = await open({ finds: { DOGE: { ok: true, q: "DOGE", rows: [] } } });
  const box = page.locator(".fund-find input");
  await box.fill("doge");
  await page.getByText(sp(tr("fund_find_none").replace("{q}", "DOGE"))).waitFor();
  assert.equal(await page.locator(".fund-rows").count(), 0);
  await box.fill("zzz");
  await page.getByText(tr("fund_fail")).waitFor();
  assert.equal(await page.locator(".fund-rows").count(), 0);
  await page.locator(".lq-retry").click();
  const zzz = () => asked.filter((x) => x === "q:ZZZ").length;
  for (let i = 0; i < 50 && zzz() < 2; i++) await page.waitForTimeout(100);
  assert.equal(zzz(), 2);  // «ещё раз» — новый запрос
  await page.getByText(tr("fund_fail")).waitFor();
  // Кириллица и знаки — не тикер: в запрос не уходит ничего, доска на месте.
  await box.fill("бтк");
  await page.locator(".reel").waitFor();
  assert.equal(asked.filter((x) => x.startsWith("q:")).length, 3);
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("доска стала короче, пока листали: пустая страница — назад к первой, а не «аномалий нет»", async () => {
  const { ctx, page, errors, asked } = await open({
    fund: { dydx: DYDX.slice(0, 20) }, fundN: { dydx: 45 }, pages: { "dydx:20": { ok: true, ex: "dydx", total: 20, rows: [] } },
  });
  await page.locator(".pager button").last().click();
  for (let i = 0; i < 50 && !asked.includes("dydx:20"); i++) await page.waitForTimeout(100);
  await page.locator(".pager span", { hasText: "1 / 3" }).waitFor();
  await page.locator(".fund-rows", { hasText: "D0" }).waitFor();
  assert.equal(await page.locator(".fund-rows > *").count(), 20);
  assert.ok(!(await page.locator(".sheet").innerText()).includes("аномал"));
  assert.deepEqual(errors, []);
  await ctx.close();
});

// Как у доминации, страха и жадности, ETF (ревизия 20.12.2026).

test("весь текст карточки читается: контраст не ниже 4,5:1 (WCAG AA)", async () => {
  const { ctx, page, errors } = await open({ fund: { dydx: DYDX.slice(0, 20).map((r) => ({ ...r, next: FX.now + 900 })),
    hl: [{ ...FX.fund["hl"]![0]!, next: FX.now + 900 }] }, fundN: { dydx: 45 } });
  await page.locator(".calc-in input").first().fill("100");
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
    for (const el of document.querySelectorAll<HTMLElement>(".sheet .card *")) {
      // Буква в кружке значка, пока картинка грузится, — украшение (aria-hidden,
      // как текст логотипа): норма WCAG его не касается.
      if (el.closest(".reel, [aria-hidden='true']")) continue;
      if (![...el.childNodes].some((n) => n.nodeType === 3 && (n.textContent ?? "").trim())) continue;
      const a = lum(getComputedStyle(el).color.match(/[\d.]+/g)!.map(Number));
      const b = lum(bgOf(el));
      const k = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      if (k < 4.5) out.push(`${el.tagName}.${el.className} «${(el.textContent ?? "").trim().slice(0, 20)}» ${k.toFixed(2)}`);
    }
    return out;
  });
  assert.deepEqual(low, []);
  // Подсказка в поле поиска — не текст страницы, но читать её тоже надо.
  const ph = await page.locator(".fund-find input").evaluate((el) => {
    const c = getComputedStyle(el, "::placeholder").color.match(/[\d.]+/g)!.map(Number);
    const lum = (m: number[]) => {
      const f = (v: number) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
      return 0.2126 * f(m[0]!) + 0.7152 * f(m[1]!) + 0.0722 * f(m[2]!);
    };
    // Фон поля полупрозрачный поверх карточки — берём карточку (темнее — строже не будет).
    const card = lum([7, 14, 30]);
    const a = lum(c);
    return (Math.max(a, card) + 0.05) / (Math.min(a, card) + 0.05);
  });
  assert.ok(ph >= 4.5, `подсказка поиска ${ph.toFixed(2)}:1`);
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("экраны ×1, ×2, ×3: место для пальца — кнопки и поля не меньше 32 px", async () => {
  for (const dpr of [1, 2, 3]) {
    const { ctx, page } = await open({ dpr, fund: { dydx: DYDX.slice(0, 20) }, fundN: { dydx: 45 } });
    await page.locator(".fund-find input").fill("b");
    await page.locator(".fund-find input").fill("");
    const small = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>(".sheet .card button, .sheet .card input")]
      .map((el) => ({ el, b: el.getBoundingClientRect() }))
      // Полпикселя допуска: на ×3 размеры дробные (32 px «?» в CI — 31,99).
      .filter(({ b }) => b.width > 0 && (b.width < 31.5 || b.height < 31.5))
      .map(({ el, b }) => `${el.className || el.tagName} «${(el.textContent ?? "").slice(0, 8)}» ${Math.round(b.width)}×${Math.round(b.height)}`));
    assert.deepEqual(small, [], `×${dpr}`);
    await ctx.close();
  }
});

test("часы телефона отстают на 10 дней: строки на месте, ложного отсчёта «240ч» нет", async () => {
  const { ctx, page, errors } = await open({ clockAt: FX.now - 10 * 86_400 });
  assert.ok((await page.locator(".fund-rows").innerText()).includes("HYPE"));
  assert.equal(await page.locator(".fund-left").count(), 0);
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("16 языков: ни ключей вместо текста, ни незаполненных подстановок {q} {t} {h}", async () => {
  for (const lang of LANGS) {
    const { ctx, page } = await open({ lang, fund: { hl: [{ ...FX.fund["hl"]![0]!, next: FX.now + 900 }], dydx: [{ ...FX.fund["dydx"]![0]!, per: 3,
      day: FX.fund["dydx"]![0]!.rate * 3, next: FX.now + 4000 }] } });
    await page.locator(".calc-in input").first().fill("100");
    const text = await page.locator(".sheet").innerText();
    assert.doesNotMatch(text, /\b(fund|calc|q_fund)_[a-z_]+\b/, lang);
    assert.doesNotMatch(text, /\{[a-z]+\}/, lang);
    await page.locator(".fund-find input").fill("zzz");
    await page.locator(".fund-find-x").waitFor();
    const found = await page.locator(".sheet").innerText();
    assert.doesNotMatch(found, /\{[a-z]+\}|\b(fund|calc)_[a-z_]+\b/, lang);
    await ctx.close();
  }
});

// Третья ревизия (25.12.2026).

test("маленькая ставка — не «+0,00%»: две значащие цифры; совсем крошечная — «<0,000001%»", async () => {
  const h = FX.fund["hl"]![0]!;
  const { ctx, page, errors } = await open({ fund: { hl: [
    { ...h, sym: "MINA", rate: -0.00012674, day: -0.00012674 * 24 },  // вживую: −0,0030 % в сутки
    { ...h, sym: "CFX", rate: 0.00001447, day: 0.00001447 * 24 },     // 0,000014 % за выплату
    { ...h, sym: "DUST", rate: 1e-8, day: 24e-8 },
  ] } });
  const value = async (sym: string) => sp(await page.locator(".fund-rows > *", { hasText: sym }).locator(".row-val b").innerText());
  const pay = async (sym: string) => sp(await page.locator(".fund-rows > *", { hasText: sym }).locator(".fund-sub i").nth(1).innerText());
  assert.match(await value("MINA"), /^[-−]0,0030%$/);
  assert.equal(await value("CFX"), "+0,00035%");
  assert.match(await pay("CFX"), /^0,000014% /);
  assert.equal(await value("DUST"), "+<0,000001%");
  assert.match(await pay("DUST"), /^<0,000001% /);
  assert.ok(!(await page.locator(".fund-rows").innerText()).includes("0,00%"));
  assert.deepEqual(errors, []);
  await ctx.close();
});

test("кнопки страниц: свои подписи (не «Назад», как у выхода с экрана); справа налево стрелки зеркальны", async () => {
  const { ctx, page } = await open({ fund: { dydx: DYDX.slice(0, 20) }, fundN: { dydx: 45 } });
  const labels = await page.locator(".fund-pager button").evaluateAll((b) => b.map((x) => x.getAttribute("aria-label")));
  assert.deepEqual(labels, [tr("fund_page_prev"), tr("fund_page_next")]);
  await ctx.close();
  const ar = await open({ lang: "ar", fund: { dydx: DYDX.slice(0, 20) }, fundN: { dydx: 45 } });
  const tf = await ar.page.locator(".fund-pager button").first().evaluate((b) => getComputedStyle(b).transform);
  assert.match(tf, /^matrix\(-1, 0, 0, 1/);
  await ar.ctx.close();
});

// Четвёртая ревизия (26.12.2026).

test("значки монет с CoinGecko на ×2–×3 — «large» (250 точек), на ×1 — лёгкий «small» (50)", async () => {
  const png = await readFile(join(HTML, "coins/venues/hyperliquid.png"));
  for (const [dpr, want] of [[3, "/large/"], [1, "/small/"]] as const) {
    const { ctx, page, errors } = await open({ dpr, fund: { dydx: [{ ...DYDX[0]!, sym: "AEVO" }] } });
    await ctx.route(`${base}/cglogo/**`, (r) => r.fulfill({ contentType: "image/png", body: png }));
    await page.reload();
    await page.locator(".burger").click();
    await page.locator(".drawer-row", { hasText: tr("ui_tab_funding") }).evaluate((el: HTMLElement) => el.click());
    const img = page.locator(".fund-rows .ci img");
    await page.waitForFunction(() => {
      const i = document.querySelector<HTMLImageElement>(".fund-rows .ci img");
      return !!i && i.complete && i.naturalWidth > 0 && i.currentSrc.includes("/cglogo/");
    });
    assert.match((await img.getAttribute("srcset")) ?? "", /\/small\/.+ 1x, .+\/large\/.+ 2x$/);
    assert.ok((await img.evaluate((i: HTMLImageElement) => i.currentSrc)).includes(want), `×${dpr}`);
    assert.deepEqual(errors, []);
    await ctx.close();
  }
});
