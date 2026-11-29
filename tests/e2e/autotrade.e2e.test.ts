/*
 * «Автоторговля» — закрытая вкладка владельца в настоящем браузере.
 *
 * Владельцу (me.owner) — пункт в меню и экран со статистикой бэктеста
 * (образец — tests/fixtures/autotrade_summary.json, синтетика). Остальным —
 * ни пункта, ни запроса к закрытому адресу. Ответ сервера «нет» (404) —
 * экран говорит об этом, а не падает. Узкий экран — ничего не вылезает.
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
  ".png": "image/png", ".webp": "image/webp", ".json": "application/json", ".woff2": "font/woff2", ".ttf": "font/ttf", ".ico": "image/x-icon",
};
const SUMMARY = JSON.parse(await readFile(new URL("../fixtures/autotrade_summary.json", import.meta.url), "utf8")) as
  Record<string, unknown>;
const T = 1_795_000_000;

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

interface Opts { owner: boolean; reply?: "ok" | "404"; width?: number; on?: boolean; live?: Record<string, unknown>;
  backtest?: Record<string, unknown>; running?: boolean; progress?: string }

/** Реальная торговля — ответ сервера из образцов файлов службы (договор:
 *  tests/test_autotrade_contract.py сверяет его с wt_autotrade.live). */
const LIVE = JSON.parse(await readFile(new URL("../fixtures/autotrade_live.json", import.meta.url), "utf8")) as
  Record<string, unknown>;

async function open(o: Opts): Promise<{ ctx: BrowserContext; page: Page; errors: string[]; asked: string[] }> {
  const ctx = await browser.newContext({ viewport: { width: o.width ?? 360, height: 1400 }, timezoneId: "UTC" });
  const page = await ctx.newPage();
  const errors: string[] = [];
  const asked: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("request", (r) => asked.push(r.url()));
  await page.clock.setFixedTime(T * 1000);
  await ctx.route((url) => !url.href.startsWith(base), (r) => r.abort());
  await ctx.route(`${base}/api/**`, (r) => r.fulfill({ contentType: "application/json", body: '{"ok":false}' }));
  await ctx.route(`${base}/api/bootstrap`, (r) => r.fulfill({ contentType: "application/json",
    body: JSON.stringify({ ok: true, live: true, me: { plan: "premium", ...(o.owner ? { owner: true } : {}) }, wallets: [] }) }));
  let on = o.on ?? true;
  const reply = () => JSON.stringify({
    ok: true, on, backtest: o.backtest ?? SUMMARY, running: o.running ?? false, started: T - 7200,
    error: "", next: T + 40_000, live: o.live ?? null,
    ...(o.progress ? { progress: o.progress } : {}) });
  await ctx.route(`${base}/api/owner/autotrade`, (r) => o.reply === "404"
    ? r.fulfill({ status: 404, contentType: "application/json", body: '{"ok":false,"error":"not_found"}' })
    : r.fulfill({ contentType: "application/json", body: reply() }));
  for (const [path, value] of [["start", true], ["stop", false]] as const) {
    await ctx.route(`${base}/api/owner/autotrade/${path}`, (r) => {
      asked.push(`POST ${path}`);
      on = value;
      return r.fulfill({ contentType: "application/json", body: reply() });
    });
  }
  await page.addInitScript(() => {
    if (window !== window.top || sessionStorage.getItem("e2e")) return;
    sessionStorage.setItem("e2e", "1");
    localStorage.clear();
    localStorage.setItem("wt-miniapp-v7", JSON.stringify({ state: { lang: "ru", langPinned: true }, version: 9 }));
  });
  await page.goto(`${base}/#tgWebAppData=${encodeURIComponent(`user=${encodeURIComponent('{"id":1}')}&hash=x`)}`);
  await page.evaluate(() => document.fonts.ready);
  await page.addStyleTag({ content: "#sp{display:none!important}" });
  await page.locator(".burger").click();
  await page.locator(".drawer-row").first().waitFor();
  return { ctx, page, errors, asked };
}

describe("закрытая вкладка «Автоторговля»", () => {
  test("не владельцу — ни пункта, ни запроса", async () => {
    const { ctx, page, errors, asked } = await open({ owner: false });
    assert.equal(await page.locator(".drawer-row", { hasText: "Автоторговля" }).count(), 0);
    assert.ok(!asked.some((u) => u.includes("/api/owner/")), asked.join("\n"));
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("владельцу — пункт меню и статистика бэктеста", async () => {
    const { ctx, page, errors } = await open({ owner: true });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText(SUMMARY["verdict"] ? "Правила окупаются" : "Правила пока не окупаются").waitFor();
    for (const s of ["Бэктест: общая статистика", "Винрейт", "Макс. просадка", "Худшая серия", "Критерий", "Правила",
      "Сигналы в повторе", "не отобранный трейдер — 40 · цена хуже 0,2 % от его входа — ждали — 3 · вошли — 2 · все 3 стойла заняты — 1",
      "Последняя четверть периода",
      "Первые три четверти", "Капитал на всём периоде", "По бумагам", "Последние сделки модели",
      "Бэктест: откуда плюс и минус", "Вслед за трейдером", "Открыта на конец данных", "Винрейт для нуля",
      "Пересчитать сейчас", "Бэктест: открытая позиция модели", "ETH · шорт", "Открытые на конец"]) {
      assert.ok(await screen.getByText(s).first().isVisible(), s);
    }
    assert.ok(await screen.locator(".trend-svg").isVisible());
    const wr = await screen.getByText("Винрейт").first().locator("xpath=ancestor::*[@class='row'][1]").innerText();
    assert.match(wr, /50[.,]0/, wr);
    // Откуда минус: открытая — весь минус; винрейт для нуля 0.06 / (1.11 + 0.06) = 5.1 %.
    const lossRow = await screen.getByText("Открыта на конец данных").locator("xpath=ancestor::*[@class='row'][1]").innerText();
    assert.match(lossRow, /100\s*% всех минусов/, lossRow);
    assert.match(lossRow, /1 сделка/, lossRow);
    const need = await screen.getByText("Винрейт для нуля").locator("xpath=ancestor::*[@class='row'][1]").innerText();
    assert.match(need, /5[.,]1/, need);
    // Один расчёт — по текущим правилам: вариантов и разбора сигналов нет.
    for (const s of ["Бэктест: варианты правил", "Бэктест: куда идёт цена после сигнала"]) {
      assert.equal(await screen.getByText(s).count(), 0, s);
    }
    // До комиссий: 1,05 + 0,5 = +1,55; половины периода +0,6 / +0,45 — плюс в обеих.
    const gross = await screen.getByText("До комиссий").locator("xpath=ancestor::*[@class='row'][1]").innerText();
    assert.match(gross, /\+\$1[.,]55/, gross);
    assert.match(gross, /комиссии \$0[.,]50?/, gross);
    const half = await screen.getByText("Половины периода").locator("xpath=ancestor::*[@class='row'][1]").innerText();
    assert.match(half, /\+\$0[.,]60? \/ \+\$0[.,]45/, half);
    assert.match(half, /плюс в обеих — похоже, не случайность/, half);
    // Открытая позиция модели: вход, цена сейчас, выход — с трейдером (своего тейка нет).
    const act = await screen.getByText("ETH · шорт", { exact: true }).first().locator("xpath=ancestor::*[@class='row'][1]").innerText();
    for (const s of [/по 2\s998,5/, /сейчас 3\s000/, /выход — вместе с трейдером/, /держим 235 ч/]) assert.match(act, s);
    assert.doesNotMatch(act, /тейк/, act);
    assert.ok(await screen.getByText(/плечо — его, до 10×, маржа трейдеров без данных — кросс \(его капитал — стойло\), 3 стойла по 33[.,]33% капитала, доливы — пока маржа позиции меньше 95% стойла; ликвидация — по маркировочной цене; комиссия 0[.,]05% за сторону \(лимиты — 0[.,]02%\)/).isVisible(), "размер и комиссия");
    assert.ok(await screen.getByText(/минутные свечи OKX .*бумаги — как у счёта: европейский OKX, бессрочные XPERP \(38, исключено OKX — 1\)/).isVisible(), "бумаги счёта");
    assert.ok(await screen.getByText(/проскальзывание 0[.,]05%; фандинг .*0[.,]12 \(уже в итогах\)/).isVisible(), "проскальзывание и фандинг");
    // Затраты и задержка — откуда взяты; точность бэктеста — худшая из трёх.
    assert.ok(await screen.getByText(/комиссии 0[.,]05% \/ 0[.,]02% — живой бот; задержка ведения копии 21[.,]5 с — живой бот \(4 выходов\); проскальзывание входа 0[.,]04% — живой бот \(3 сделок\); маржа и плечо как у бота — 2 входов/).isVisible(), "калибровка");
    const acc = await screen.getByText("Точность бэктеста", { exact: true }).locator("xpath=ancestor::*[@class='row'][1]").innerText();
    assert.match(acc, /18[.,]2 %/, acc);
    assert.match(acc, /решения 97[.,]5 % \(сигналов 40: вошли или нет — так же, как бот\); сделки 66[.,]7 %/, acc);
    assert.match(acc, /итог 18[.,]2 % \(бот .*0[.,]11%, бэктест .*0[.,]2\d?%/, acc);
    // Сверка с реальной торговлей: совпавшие пары, разницы, построчно.
    assert.ok(await screen.getByText("Бэктест: сверка с реальной торговлей").isVisible());
    const matched = await screen.getByText("Совпали", { exact: true }).locator("xpath=ancestor::*[@class='row'][1]").innerText();
    assert.match(matched, /2 из 3/, matched);
    assert.match(matched, /тот же сигнал трейдера/, matched);
    assert.match(matched, /только у бота — 1, только у бэктеста — 1/, matched);
    assert.ok(await screen.getByText("+0.6 мин").isVisible(), "бэктест входит позже бота");
    assert.ok(await screen.getByText("-0.045 п. п.").isVisible(), "итог сделки — бэктест минус бот");
    assert.ok(await screen.getByText(/бэктест не вошёл/).isVisible(), "сделка только у бота");
    assert.ok(await screen.getByText(/SOL · шорт · /).isVisible());
    // Сделки модели — с трейдером и сколько держали; пропуск «выход не попал в базу» — по-русски.
    assert.ok(await screen.getByText(/ч · трейдер 0xb1c2d3e4…/).first().isVisible(), "трейдер в сделках модели");
    assert.ok(await screen.getByText(/выход трейдера не попал в базу — вышли на его следующей сделке — 1/).isVisible());
    assert.ok(await screen.getByText(/капитал \$124[.,]8\d? → \$125[.,]9/).first().isVisible(), "капитал на начало и конец");
    // Прежних правил во вкладке нет.
    for (const s of ["Лучший набор", "По пределу догона", "Против китов", "Торгуем на", "По времени суток", "Тейк"]) {
      assert.equal(await screen.getByText(s, { exact: true }).count(), 0, s);   // заголовки строк прежней сетки
    }
    // Ничего не вылезает за правый край узкого экрана.
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(wide <= 0, `шире экрана на ${wide}px`);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сверка без сделок бота — вкладка так и говорит", async () => {
    const check = { ...(SUMMARY["check"] as Record<string, unknown>), live: 0, matched: 0, live_only: 0, model_only: 0, rows: [] };
    const { ctx, page, errors } = await open({ owner: true, backtest: { ...SUMMARY, check } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Сделок бота за период нет").waitFor();
    assert.equal(await screen.getByText("Совпали", { exact: true }).count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("«Старт» и «Стоп» переключают модуль", async () => {
    const { ctx, page, errors, asked } = await open({ owner: true, on: false });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Остановлен", { exact: true }).waitFor();
    const start = screen.getByRole("button", { name: "Старт", exact: true });
    const stop = screen.getByRole("button", { name: "Стоп", exact: true });
    assert.ok(await stop.isDisabled());
    assert.ok(await screen.getByRole("button", { name: "Пересчитать сейчас" }).isEnabled(), "пересчёт — и при «Стопе»");
    await start.click();
    await screen.getByText("Включён", { exact: true }).waitFor();
    assert.ok(await start.isDisabled());
    await stop.click();
    await screen.getByText("Остановлен", { exact: true }).waitFor();
    assert.deepEqual(asked.filter((u) => u.startsWith("POST")), ["POST start", "POST stop"]);
    // Кнопки рядом и целиком на узком экране.
    const [a, b] = [await start.boundingBox(), await stop.boundingBox()];
    assert.ok(a && b && Math.abs(a.y - b.y) < 1 && a.x + a.width <= b.x && b.x + b.width <= 360, JSON.stringify([a, b]));
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("реальная торговля: бот, позиция, чужая позиция, статистика, сделки", async () => {
    const { ctx, page, errors } = await open({ owner: true, live: LIVE });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByRole("heading", { name: "Реальная торговля на OKX" }).waitFor();
    for (const s of ["торгует", "Капитал счёта", "Позиции бота: 1", "HYPE · лонг", "BTC · не бота",
      "OKX не даёт торговать", "STX — исключены на 7 дней",
      "Последний пропуск", "у бота уже есть своя позиция", "маржа 6.17% капитала", "Стойло 1 · HYPE · лонг", "стойло $4", "Опрос отобранных", "14 мин круг",
      "Открыта вами — бот на эту бумагу не входит", "Статистика реальной торговли", "Винрейт", "Макс. просадка",
      "Сделки бота", "BTC · лонг", "Журнал бота", "Пропуски сигналов за сутки",
      "все 3 стойла заняты — 4 · цена хуже 0,2 % от его входа — ждали — 3 · не отобранный трейдер — 3"]) {
      assert.ok(await screen.getByText(s).first().isVisible(), s);
    }
    assert.equal(await screen.getByText("OKX не принимает ордера бота").count(), 0, "ключ в порядке — плашки нет");
    assert.ok(await screen.getByText(/копирование трейдеров: винрейт от 99 % \(5–200 сделок за 30 дней; не «залётные» — торгуют от 14 дней в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов\), каждую позицию закрывают полностью в течение 7 дней/).isVisible());
    assert.ok(await screen.getByText(/прямо с Hyperliquid по кругу, один трейдер в минуту \(основная площадка и xyz\) — единственный источник входов: последний — 0xc9d8e7f6…/).isVisible(), "опрос по кругу");
    assert.ok(await screen.getByText(/сигналы — только с Hyperliquid: отобранные опрашиваются по кругу, один в минуту \(база бота — только для отбора трейдеров и бэктеста\); три стойла по трети капитала, по одной позиции на бумагу: трейдер открыл позицию — бот занимает свободное стойло и входит в ту же сторону рыночным ордером, когда цена не хуже 0,2 % от его цены входа \(цена хуже — ждём до 2 часов за всеми трейдерами сразу\); для сигнала стойло — как весь депозит: маржа — как у него: изолированная — та же доля стойла, какую он вложил в позицию от своего капитала, плечо — его \(выше 10× — 10×\), поэтому и ликвидация — как у него; кросс — и у нас кросс, а весь его капитал — наше стойло \(позиция — стойло × его позиция \/ его капитал, не больше 10 стойл; ликвидацию держит весь счёт\); сделка закрылась — стойло свободно, бот берёт следующий сигнал; держим, сколько держит он \(выхода по времени нет\); дальше — как он: долил — доливаем в его пропорции, пока маржа позиции меньше 95 % её стойла \(дальше не усредняем\), закрыл часть — закрываем ту же долю; доливы и частичные закрытия — лимитным ордером по своей стороне стакана \(комиссия мейкера меньше\), не исполнился за 20 секунд — переставляем по новой цене, пока не исполнится; закрыл 90 % позиции и больше — закрываем всё/).isVisible());
    // Копия трейдера: своего тейка и стопа нет — повторяем за ним.
    assert.ok(await screen.getByText(/· трейдер 0xb1c2d3e4….*· плечо 5× · маржа 6\.17% капитала \(изолированная\) · стойло \$4/).first().isVisible(), "трейдер, плечо и изолированная маржа позиции");
    assert.ok(await screen.getByText(/вместе с трейдером 0xb1c2d3e4…: его позицию проверяем раз в 30 секунд — сработал его тейк или стоп, закрыл часть, долил — мы так же: лимитом по стакану/).isVisible());
    assert.ok(await screen.getByText(/зеркало по времени: его позиция — раз в 30 секунд с Hyperliquid, его тейки и стопы повторяем сразу, как сработали; своего тейка и стопа нет/).isVisible());
    // Трейдеры на сутки.
    assert.ok(await screen.getByText("Трейдеры на сутки: 2 из 840").isVisible());
    // Отбор по шагам — какое правило сколько отсеяло.
    assert.ok(await screen.getByText("Отбор трейдеров по шагам").isVisible());
    assert.ok(await screen.getByText("винрейт от 99 %", { exact: true }).isVisible());
    assert.ok(await screen.getByText("Без правила «закрытия в 2 разных днях»").isVisible());
    assert.ok(await screen.getByText("столько было бы трейдеров, если снять только его").first().isVisible());
    assert.ok(await screen.getByText("Трейдеров для копирования", { exact: true }).isVisible(), "сколько трейдеров — строкой у бота");
    assert.ok(await screen.getByText(/винрейт от 99 %, 5–200 сделок за 30 дней, торгуют от 14 дней в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов, каждая позиция закрыта полностью в течение 7 дней — из 840 трейдеров с закрытиями/).isVisible());
    assert.ok(await screen.getByText(/14 сделок за 30 дней · в плюс 14 \(100%\) · самая долгая позиция 6.5 ч/).first().isVisible());
    assert.equal(await screen.getByText("Закрываем по рынку", { exact: true }).count(), 0);
    assert.equal(await screen.getByText("Выход", { exact: true }).count(), 1, "у позиции — свой выход");
    // Прежних правил (киты, тейк, стоп, 5 % на сделку, до 3 позиций) нет.
    for (const re of [/против китов/, /приоритетный кит/, /китов \d/, /маржа на сделку всегда 5 %/, /позиций до 3/, /тейк \d/]) {
      assert.equal(await screen.getByText(re).count(), 0, String(re));
    }
    // Ордер входа (по рынку с границей) ещё не проверен — своей строкой.
    assert.ok(await screen.getByText("SOL · лонг · вход").isVisible());
    assert.ok(await screen.getByText(/рыночный ордер отправлен .+ при цене 150[.,]1 — проверяем исполнение; биржа снимет без сделки — входа не будет/).isVisible());
    assert.equal(await screen.getByText("Реальная торговля не установлена").count(), 0);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(wide <= 0, `шире экрана на ${wide}px`);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("ключу OKX закрыт рынок — вкладка говорит об этом прямо", async () => {
    const why = "OKX 50124: This API Key does not have trading permission for the market — ключу API закрыт этот рынок";
    const { ctx, page, errors } = await open({ owner: true, live: { ...LIVE, opens: [], key_problem: why,
      skips_24h: { market: 7, chase: 1 } } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("OKX не принимает ордера бота").waitFor();
    assert.ok(await screen.getByText(/ключу API закрыт этот рынок.*бумаги не исключаются/).first().isVisible());
    assert.ok(await screen.getByText("ключу OKX закрыт рынок — 7 · цена хуже 0,2 % от его входа — ждали — 1").isVisible());
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(wide <= 0, `шире экрана на ${wide}px`);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("трейдер вышел — вкладка говорит, что бот выходит по рынку", async () => {
    const [open0] = LIVE["opens"] as Record<string, unknown>[];
    const leaving = { ...open0, exit_why: "трейдер вышел" };
    const { ctx, page, errors } = await open({ owner: true, live: { ...LIVE, opens: [leaving] } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Закрываем по рынку", { exact: true }).waitFor();
    assert.ok(await screen.getByText("трейдер вышел — бот закрывает позицию рыночным ордером").isVisible());
    assert.equal(await screen.getByText("Выход", { exact: true }).count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("позиция без трейдера (запись потеряна) — вкладка просит закрыть её самому", async () => {
    const { wallet: _w, ...open0 } = (LIVE["opens"] as Record<string, unknown>[])[0]!;
    const { ctx, page, errors } = await open({ owner: true, live: { ...LIVE, opens: [open0] } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText(/трейдер неизвестен \(запись позиции потеряна\) — вслед за ним её не ведём; бот её не закрывает — закройте её сами в OKX/).waitFor();
    assert.equal(await screen.getByText(/его позицию проверяем раз в 30 секунд/).count(), 0, "позицию без трейдера бот не ведёт");
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("бэктест-повтор по правилам живого бота и ход пересчёта", async () => {
    const { ctx, page, errors } = await open({ owner: true, running: true,
      progress: "повтор: 40 % (400 000 из 1 000 000 сделок трейдеров), сделок 3, запросов к OKX 120" });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText(/повтор: 40 % \(400 000 из 1 000 000 сделок трейдеров\)/).waitFor();
    assert.ok(await screen.getByText(/копирование трейдеров: на каждые сутки — отобранные по их сделкам за 30 дней ДО этих суток \(без взгляда в будущее\)/).first().isVisible());
    assert.ok(await screen.getByText(/три стойла по трети капитала, по одной позиции на бумагу; его новую позицию бот видит на своём опросе по кругу \(один трейдер в минуту; открыл и закрыл между визитами — не видит\) — вход с той свечи, где цена не хуже 0,2 % от его входа \(вход по рынку, с проскальзыванием\) \(ждём до 2 часов за всеми трейдерами сразу\), маржа — как у него: кросс — его капитал — наше стойло \(ликвидацию держит весь счёт\), изолированная — его доля капитала от стойла, плечо — его, не выше 10×, ликвидация — по марже позиции \(режима маржи в базе нет — как задано в итоге; входы бота — как у него\); его доливки — в его пропорции, пока маржа позиции меньше 95 % её стойла, закрытия — в той же доле \(доливы и частичные закрытия — лимитом мейкера, без проскальзывания\) \(закрыл 90 % и больше — закрываем всё\) — когда бот видит его сделку \(задержка ведения копии\), по цене внутри минуты; его выход не попал в базу — выходим на его следующей сделке; он ликвидирован — выходим; держим, сколько держит он; своего тейка и стопа нет/).first().isVisible());
    assert.ok(await screen.getByText("Трейдеров в сутки").isVisible());
    assert.ok(await screen.getByText("2–3").isVisible(), "от 2 до 3 трейдеров в сутки");
    assert.ok(await screen.getByText("Наш итог по трейдерам").isVisible());
    assert.ok(await screen.getByText("Трейдеры на последние сутки повтора").isVisible());
    assert.ok(await screen.getByText("0xb1c2d3e4…").first().isVisible());
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(wide <= 0, `шире экрана на ${wide}px`);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("испорченный ответ — вкладка не падает и не рисует мусор", async () => {
    const stats = { ...(LIVE["stats"] as Record<string, unknown>), net: "1e999" };
    const { ctx, page, errors } = await open({ owner: true, live: { ...LIVE, stats } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    await page.getByText("Нет доступа или нет связи с сервером").waitFor();
    assert.equal(await page.getByText("Статистика реальной торговли").count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сервер ответил «нет» — экран так и говорит", async () => {
    const { ctx, page, errors } = await open({ owner: true, reply: "404" });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    await page.getByText("Нет доступа или нет связи с сервером").waitFor();
    assert.deepEqual(errors, []);
    await ctx.close();
  });
});
