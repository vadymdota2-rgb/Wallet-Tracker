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
  fund?: Record<string, unknown>;
  fundN?: Record<string, unknown>;
  /** Ответ /api/fund по смещению; нет — {"ok":false}. */
  pages?: Record<string, unknown>;
}
interface Opened { ctx: BrowserContext; page: Page; errors: string[]; asked: string[] }

async function open(o: Opts = {}): Promise<Opened> {
  const lang = o.lang ?? "ru";
  const ctx = await browser.newContext({ viewport: { width: o.width ?? 360, height: 900 }, timezoneId: "UTC",
    locale: lang === "ar" ? "ar" : "ru-RU" });
  const page = await ctx.newPage();
  const errors: string[] = [];
  const asked: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.clock.setFixedTime(FX.now * 1000);
  await ctx.route((url) => !url.href.startsWith(base), (r) => r.abort());
  await ctx.route(`${base}/api/**`, (r) => r.fulfill({ contentType: "application/json", body: '{"ok":false}' }));
  await ctx.route(`${base}/api/bootstrap`, (r) => r.fulfill({ contentType: "application/json", body: JSON.stringify({
    ok: true, live: true, me: { plan: "premium" }, wallets: [], fund: o.fund ?? FX.fund, fundN: o.fundN ?? FX.fundN }) }));
  await ctx.route(`${base}/api/fund?**`, (r) => {
    const u = new URL(r.request().url());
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
  await page.locator(".burger").click();
  await page.locator(".drawer-row", { hasText: tr("ui_tab_funding", lang) }).evaluate((el: HTMLElement) => el.click());
  await page.locator(".fund-src").waitFor();
  return { ctx, page, errors, asked };
}

const tabs = (page: Page) => page.locator(".reel [role=tab] > span:not(.v-ic)").allInnerTexts().then((x) => x.map(sp));

test("только Hyperliquid, dYdX, Paradex и Lighter; источник подписан под досками", async () => {
  const { ctx, page, errors } = await open();
  assert.deepEqual(await tabs(page), ["Hyperliquid", "dYdX", "Paradex", "Lighter"]);
  assert.equal(sp(await page.locator(".fund-src").innerText()), sp(tr("fund_src")));
  const text = await page.locator("body").innerText();
  for (const gone of ["Binance", "Bybit", "OKX", "Orderly", "Aster", "Deribit", "Coinbase", "CoinGecko"]) {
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

