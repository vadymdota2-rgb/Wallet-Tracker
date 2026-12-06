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
  backtest?: Record<string, unknown>; running?: boolean; progress?: string; accounts?: Record<string, unknown>[];
  timers?: boolean; kept?: Record<string, unknown>[]; detail?: Record<string, Record<string, unknown>>;
  trader?: Record<string, Record<string, unknown>>; banned?: { wallet: string; at: number }[] }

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
  // timers — часы и таймеры страницы под тестом (clock.runFor), иначе — только время.
  if (o.timers) await page.clock.install({ time: T * 1000 });
  else await page.clock.setFixedTime(T * 1000);
  await ctx.route((url) => !url.href.startsWith(base), (r) => r.abort());
  await ctx.route(`${base}/api/**`, (r) => r.fulfill({ contentType: "application/json", body: '{"ok":false}' }));
  await ctx.route(`${base}/api/bootstrap`, (r) => r.fulfill({ contentType: "application/json",
    body: JSON.stringify({ ok: true, live: true, me: { plan: "premium", ...(o.owner ? { owner: true } : {}) }, wallets: [] }) }));
  let on = o.on ?? true;
  const reply = () => JSON.stringify({
    ok: true, on, backtest: o.backtest ?? SUMMARY, running: o.running ?? false, started: T - 7200,
    error: "", next: T + 40_000, live: o.live ?? null,
    ...(o.progress ? { progress: o.progress } : {}), ...(o.accounts ? { accounts: o.accounts } : {}),
    ...(o.kept ? { kept: o.kept } : {}), ...(o.banned ? { banned: o.banned } : {}),
    ...(o.live && o.banned ? { live: { ...o.live, leaders: { ...(o.live["leaders"] as Record<string, unknown>),
      top: ((o.live["leaders"] as Record<string, unknown>)["top"] as { wallet: string }[])
        .filter((t) => !o.banned?.some((b) => b.wallet === t.wallet)) } } } : {}) });
  await ctx.route(`${base}/api/owner/autotrade`, (r) => o.reply === "404"
    ? r.fulfill({ status: 404, contentType: "application/json", body: '{"ok":false,"error":"not_found"}' })
    : r.fulfill({ contentType: "application/json", body: reply() }));
  await ctx.route(`${base}/api/owner/autotrade/run`, (r) => {
    asked.push("POST run");
    return r.fulfill({ contentType: "application/json", body: '{"ok":true,"started":true,"running":true}' });
  });
  for (const [path, value] of [["start", true], ["stop", false]] as const) {
    await ctx.route(`${base}/api/owner/autotrade/${path}`, (r) => {
      asked.push(`POST ${path}`);
      on = value;
      return r.fulfill({ contentType: "application/json", body: reply() });
    });
  }
  // Разворот трейдера (wt_autotrade.trader_detail): всё о нём по кошельку; нет — not_found.
  await ctx.route(`${base}/api/owner/autotrade/trader?*`, (r) => {
    const w = new URL(r.request().url()).searchParams.get("wallet") ?? "";
    asked.push(`GET trader ${w}`);
    return r.fulfill({ contentType: "application/json", body: JSON.stringify(o.trader?.[w] ?? { ok: false, error: "not_found" }) });
  });
  // Сохранить из отобранных (wt_autotrade.kept_add) — что прислали и ответ с ним.
  await ctx.route(`${base}/api/owner/autotrade/kept/add`, (r) => {
    const body = JSON.parse(r.request().postData() ?? "{}") as Record<string, string>;
    asked.push(`POST kept/add ${JSON.stringify(body)}`);
    o.kept = [...(o.kept ?? []), { wallet: body["wallet"], trades: 0, wins: 0, pnl: 0, accounts: 0, since: T * 1000, manual: true }];
    return r.fulfill({ contentType: "application/json", body: reply() });
  });
  // Сохранённые трейдеры: удалить (wt_autotrade.kept_remove) — что прислали и ответ без него.
  await ctx.route(`${base}/api/owner/autotrade/kept/remove`, (r) => {
    const body = JSON.parse(r.request().postData() ?? "{}") as Record<string, string>;
    asked.push(`POST kept/remove ${JSON.stringify(body)}`);
    o.kept = (o.kept ?? []).filter((k) => k["wallet"] !== body["wallet"]);
    return r.fulfill({ contentType: "application/json", body: reply() });
  });
  // Бан кандидата и снятие (wt_autotrade.kept_ban/kept_unban) — что прислали; ответ — без него в отобранных.
  for (const name of ["ban", "unban"] as const) {
    await ctx.route(`${base}/api/owner/autotrade/kept/${name}`, (r) => {
      const body = JSON.parse(r.request().postData() ?? "{}") as Record<string, string>;
      asked.push(`POST kept/${name} ${JSON.stringify(body)}`);
      const rest = (o.banned ?? []).filter((b) => b.wallet !== body["wallet"]);
      o.banned = name === "ban" ? [{ wallet: body["wallet"] ?? "", at: T * 1000 }, ...rest] : rest;
      return r.fulfill({ contentType: "application/json", body: reply() });
    });
  }
  // Разворот друга (wt_autotrade.account_detail): статистика и история по id; нет — not_found.
  await ctx.route(`${base}/api/owner/autotrade/account?*`, (r) => {
    const id = new URL(r.request().url()).searchParams.get("id") ?? "";
    asked.push(`GET account ${id}`);
    const d = o.detail?.[id];
    return r.fulfill({ contentType: "application/json", body: JSON.stringify(d ?? { ok: false, error: "not_found" }) });
  });
  // Счета друзей: сервер (wt_autotrade.account_*) — что прислали и ответ с новым списком.
  await ctx.route(`${base}/api/owner/autotrade/accounts/*`, (r) => {
    const op = r.request().url().split("/").pop() ?? "";
    const body = JSON.parse(r.request().postData() ?? "{}") as Record<string, string>;
    asked.push(`POST accounts/${op} ${JSON.stringify(body)}`);
    const list = o.accounts ?? [];
    if (op === "add") list.push({ id: "0f0f0f0f", name: body["name"], on: false, alive: false, equity: null, opens: 0,
      trades: 0, net: 0, error: "", simulated: false });
    for (const a of list) if (a["id"] === body["id"]) a["on"] = op === "start" ? true : op === "stop" ? false : a["on"];
    if (op === "start_all" || op === "stop_all") for (const a of list) a["on"] = op === "start_all";
    if (op === "remove") return r.fulfill({ contentType: "application/json",
      body: '{"ok":false,"error":"busy"}' });
    o.accounts = list;
    return r.fulfill({ contentType: "application/json", body: reply() });
  });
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
    assert.equal(await page.locator(".drawer-row", { hasText: "Бэктест" }).count(), 0);
    assert.ok(!asked.some((u) => u.includes("/api/owner/")), asked.join("\n"));
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("владельцу — пункт меню «Бэктест» и вся статистика бэктеста в нём", async () => {
    const { ctx, page, errors } = await open({ owner: true });
    await page.locator(".drawer-row", { hasText: "Бэктест" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText(SUMMARY["verdict"] ? "Правила окупаются" : "Правила пока не окупаются").waitFor();
    for (const s of ["Бэктест: общая статистика", "Винрейт", "Макс. просадка", "Худшая серия", "Критерий", "Правила",
      "Сигналы в повторе", "доступной маржи нет — 40 · вошли — 2 · выход трейдера не попал в базу — вышли на его следующей сделке — 1",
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
    assert.ok(await screen.getByText(/маржа — кросс \(его капитал — половина стойла\), плечо до 10×, стойло — 33[.,]33% капитала, доливы — пока маржа позиции меньше 95% стойла; каждая сделка — тейкер: комиссия 0[.,]05% за сторону; фандинг .*0[.,]12 \(уже в итогах\)/).isVisible(), "размер, комиссия и фандинг");
    assert.ok(await screen.getByText(/цены — только из базы \(сделки Hyperliquid\); с OKX — только ставки фандинга: запросов \d+/).isVisible(), "данные");
    assert.equal(await screen.getByText(/XPERP|исключено OKX|подстройки —/).count(), 0, "бумаг счёта и мейкера в бэктесте нет");
    // Бэктест — их сделки на боте: сверки с ботом, точности и калибровки нет.
    for (const s of ["Точность бэктеста", "Бэктест: сверка с реальной торговлей", "Затраты и задержка"]) {
      assert.equal(await screen.getByText(s, { exact: true }).count(), 0, s);
    }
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

  test("«Старт» и «Стоп» переключают модуль", async () => {
    const { ctx, page, errors, asked } = await open({ owner: true, on: false });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Остановлен", { exact: true }).waitFor();
    const start = screen.getByRole("button", { name: "Старт", exact: true });
    const stop = screen.getByRole("button", { name: "Стоп", exact: true });
    assert.ok(await stop.isDisabled());
    // Бэктест — отдельной вкладкой: здесь только ссылка на неё.
    for (const s of ["Пересчитать сейчас", "Бэктест: общая статистика", "Последние сделки модели", "Правила окупаются",
      "Правила пока не окупаются", "Последняя четверть периода"]) {
      assert.equal(await screen.getByText(s, { exact: true }).count(), 0, s);
    }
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
      "Последний пропуск", "у бота уже есть своя позиция", "маржа 6.17% капитала", "ликвидация 32.5 — до неё 19.6%", "Стойло 1 · HYPE · лонг", "стойло $4", "Опрос сохранённых", "3 мин круг",
      "Открыта вами — бот на эту бумагу не входит", "Статистика реальной торговли", "Винрейт", "Макс. просадка",
      "Сделки бота", "BTC · лонг", "Журнал бота", "Пропуски сигналов за сутки",
      "все 3 стойла заняты — 4 · цена хуже 0,6 % от его входа — ждали — 3 · трейдер уже закрыл позицию — 3"]) {
      assert.ok(await screen.getByText(s).first().isVisible(), s);
    }
    assert.equal(await screen.getByText("OKX не принимает ордера бота").count(), 0, "ключ в порядке — плашки нет");
    assert.ok(await screen.getByText(/копирование трейдеров: торгуем только с сохранёнными \(их выбираете вы из кандидатов — отобранных фильтром\); фильтр: винрейт от 95 %, ROI за 30 дней от 10 % \(5–200 сделок за 30 дней; не «залётные» — торгуют от 14 дней, полностью закрыли от 3 позиций \(заходы, а не части закрытий\) минимум в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов, счёт в убытке пополняли не больше 2 раз\), каждую позицию закрывают полностью в течение 14 дней; список — раз в сутки; забаненных вами кандидатов не показываем и не опрашиваем/).isVisible());
    assert.ok(await screen.getByText(/прямо с Hyperliquid по кругу, пять трейдеров в минуту \(основная площадка и xyz\) — единственный источник входов: последний — 0xc9d8e7f6….*; с открытыми копиями — 2: мимо круга, каждые 30 с \(тот же ответ ведёт и копии\)/).isVisible(),
      "опрос по кругу и трейдеры с копиями — мимо круга");
    assert.ok(await screen.getByText(/сигналы — только с Hyperliquid: сохранённые опрашиваются по кругу, пять в минуту \(база бота — только для отбора трейдеров и бэктеста\); три стойла по трети капитала, одно — на трейдера, по одной позиции на бумагу: трейдер открыл позицию — бот занимает свободное стойло \(его следующие позиции — в том же стойле, вместе не больше стойла\) и входит в ту же сторону рыночным ордером, когда цена не хуже 0,6 % от его цены входа \(цена хуже — ждём до 10 минут за всеми трейдерами сразу\); неликвидную крипту не берём — оборот монеты на OKX за сутки от 3 млн \$, а вход по рынку — не больше 0,1 % этого оборота \(больше — урезаем; акции и золото xyz — без этого правила\); для сигнала стойло — как весь депозит: маржа — как у него: изолированная — та же доля стойла, какую он вложил в позицию от своего капитала, но не больше половины стойла, плечо — его, но не выше 5× \(он доложил маржу в позицию — докладываем и мы, до половины стойла\); кросс — и у нас кросс, а весь его капитал — половина стойла \(вторая — запас против ликвидации; позиция — половина стойла × его позиция \/ его капитал, не больше 5 стойл; ликвидацию держит весь счёт\); последняя его сделка в стойле закрылась — стойло свободно; держим, сколько держит он \(выхода по времени нет\); дальше — как он: долил — доливаем в его пропорции, пока маржа позиции меньше половины её стойла \(дальше не усредняем\), закрыл часть — закрываем ту же долю; доливы и частичные закрытия — лимитным ордером по своей стороне стакана \(комиссия мейкера меньше\), не исполнился за 20 секунд — переставляем по новой цене, пока не исполнится; закрыл 90 % позиции и больше — закрываем всё/).isVisible());
    // Копия трейдера: своего тейка и стопа нет — повторяем за ним.
    assert.ok(await screen.getByText(/· трейдер 0xb1c2d3e4….*· плечо 5× · маржа 6\.17% капитала \(изолированная\) · стойло \$4/).first().isVisible(), "трейдер, плечо и изолированная маржа позиции");
    assert.ok(await screen.getByText(/вместе с трейдером 0xb1c2d3e4…: его позицию проверяем раз в 30 секунд — сработал его тейк или стоп, закрыл часть, долил — мы так же: лимитом по стакану/).isVisible());
    assert.ok(await screen.getByText(/зеркало по времени: его позиция — раз в 30 секунд с Hyperliquid, его тейки и стопы повторяем сразу, как сработали; своего тейка и стопа нет; стоп-кран: убыток всех кросс-копий трейдера больше половины стойла \+ 10 % \(столько дала бы его полная ликвидация\) — зеркало сломано, закрываем их по рынку; вы удалили или забанили трейдера, а его копия у счёта открыта — ведём её до конца, новых его позиций не берём/).isVisible());
    // Трейдеры на сутки.
    assert.ok(await screen.getByText("Кандидаты — отобраны фильтром на сутки: 2 из 840").isVisible());
    // Отбор по шагам — какое правило сколько отсеяло.
    assert.ok(await screen.getByText("Отбор трейдеров по шагам").isVisible());
    assert.ok(await screen.getByText("винрейт от 95 %", { exact: true }).isVisible());
    assert.ok(await screen.getByText("Без правила «полностью закрыл от 3 позиций»").isVisible());
    assert.ok(await screen.getByText("Без правила «закрывал позиции минимум в 2 разных днях»").isVisible());
    assert.ok(await screen.getByText("не один удачный заход: заход — позиция, закрытая целиком (или развёрнутая); закрытая частями — всё равно один · осталось после этого правила и всех выше").isVisible(),
      "у строки воронки — что проверяет правило");
    assert.ok(await screen.getByText("столько было бы трейдеров, если снять только его").first().isVisible());
    assert.ok(await screen.getByText("Отобрано фильтром на сутки", { exact: true }).isVisible(), "сколько отобрано — строкой у бота");
    assert.ok(await screen.getByText(/винрейт от 95 %, ROI за 30 дней от 10 %, 5–200 сделок за 30 дней, торгуют от 14 дней, полностью закрыли от 3 позиций \(заходы, а не части закрытий\) минимум в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов, счёт в убытке пополняли не больше 2 раз, каждая позиция закрыта полностью в течение 14 дней — из 840 трейдеров с закрытиями/).isVisible());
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

  test("счета друзей: список, «Старт» у друга, добавить друга (ключ — только на сервер)", async () => {
    const friend = { id: "0a1b2c3d", name: "Саша", on: false, alive: true, equity: 512.5, opens: 1, trades: 3, net: 12.5,
      error: "", simulated: false };
    const broken = { id: "1b2c3d4e", name: "Петя", on: false, alive: false, equity: null, opens: 0, trades: 0, net: 0,
      error: "у ключа есть право вывода — бот такой не берёт", simulated: false };
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE, accounts: [friend, broken] });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByRole("heading", { name: "Счета друзей" }).waitFor();
    const sasha = screen.locator(".at-acc", { hasText: "Саша" });
    for (const s of [/на связи · капитал \$512[.,]5 · позиций 1 · сделок 3, итог \+\$12[.,]5/, /Остановлен/]) {
      assert.ok(await sasha.getByText(s).first().isVisible(), String(s));
    }
    assert.ok(await screen.locator(".at-acc", { hasText: "Петя" }).getByText(/право вывода/).isVisible(), "ошибка ключа — видна");
    assert.ok(await sasha.getByRole("button", { name: "Удалить" }).isDisabled(), "с позицией — не удалить");
    await sasha.getByRole("button", { name: "Старт", exact: true }).click();
    await sasha.getByText("Включён", { exact: true }).waitFor();
    assert.ok(asked.includes('POST accounts/start {"id":"0a1b2c3d"}'), asked.join("\n"));
    await screen.getByRole("button", { name: "Добавить друга" }).click();
    const save = screen.getByRole("button", { name: "Сохранить", exact: true });
    assert.ok(await save.isDisabled(), "без имени и ключа — нельзя");
    await screen.getByLabel("Имя друга").fill("Вася");
    for (const [label, v] of [["API key", "ak-1"], ["Secret key", " sk-2 "], ["Passphrase", "pp-3"]]) {
      const field = screen.getByLabel(label!, { exact: true });
      assert.equal(await field.getAttribute("type"), "password", "ключ не виден на экране");
      await field.fill(v!);
    }
    await save.click();
    await screen.locator(".at-acc", { hasText: "Вася" }).waitFor();
    assert.ok(asked.includes('POST accounts/add {"name":"Вася","key":"ak-1","secret":"sk-2","passphrase":"pp-3"}'),
              asked.join("\n"));
    const petya = screen.locator(".at-acc", { hasText: "Петя" });
    // «Заменить ключ» → «Отмена»: поля ключа убраны, на сервер ничего не ушло.
    await petya.getByRole("button", { name: "Заменить ключ" }).click();
    await petya.getByLabel("Secret key", { exact: true }).fill("sk-x");
    await petya.getByRole("button", { name: "Отмена" }).click();
    assert.equal(await petya.getByLabel("Secret key", { exact: true }).count(), 0, "отмена — поля ключа убраны");
    assert.ok(!asked.some((u) => u.startsWith("POST accounts/key")), "отмена — ключ не отправлен");
    // Подтверждение — второй кнопкой во вкладке (без window.confirm): первое нажатие — только «взвести».
    await petya.getByRole("button", { name: "Удалить" }).click();
    await petya.getByRole("button", { name: "Точно удалить?" }).waitFor();
    assert.ok(!asked.some((u) => u.startsWith("POST accounts/remove")), "одно нажатие — не удаляет");
    await petya.getByRole("button", { name: "Точно удалить?" }).click();
    await page.getByText("Сначала «Стоп» и дождитесь").waitFor();
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("много друзей (до 500): сводка, поиск, по 30 на экран, «Старт всем»/«Стоп всем»", async () => {
    const many = Array.from({ length: 45 }, (_, i) => ({ id: i.toString(16).padStart(8, "0"), name: `Друг ${i + 1}`,
      on: i < 5, alive: true, equity: 100, opens: 0, trades: 1, net: 1, error: i === 7 ? "ключ OKX друга не принят" : "",
      simulated: false }));
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE, accounts: many });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Друзей: 45").waitFor();
    assert.ok(await screen.getByText("включено 5").isVisible());
    assert.ok(await screen.getByText(/капитал \$4[.,]5K · итог \+\$45 · с ошибкой 1/).isVisible());
    assert.equal(await screen.locator(".at-acc").count(), 30, "по 30 на экран");
    await screen.getByRole("button", { name: "Показать ещё (15)" }).click();
    assert.equal(await screen.locator(".at-acc").count(), 45);
    await screen.getByLabel("Поиск друга").fill("друг 4");
    assert.equal(await screen.locator(".at-acc").count(), 7, "«Друг 4» и «Друг 40»–«Друг 45»");
    await screen.getByLabel("Поиск друга").fill("нет такого");
    await screen.getByText("Никого не нашли").waitFor();
    let dialogs = 0;
    page.on("dialog", (d) => { dialogs += 1; void d.dismiss(); });
    await screen.getByRole("button", { name: "Старт всем" }).click();
    await screen.getByRole("button", { name: "Точно всем (45)?" }).click();
    await screen.getByText("включено 45").waitFor();
    assert.equal(dialogs, 0, "без системных окон подтверждения");
    assert.ok(await screen.getByRole("button", { name: "Старт всем" }).isDisabled());
    await screen.getByRole("button", { name: "Стоп всем" }).click();
    await screen.getByText("включено 0").waitFor();
    assert.ok(asked.includes("POST accounts/start_all {}") && asked.includes("POST accounts/stop_all {}"), asked.join("\n"));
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
    assert.ok(await screen.getByText("ключу OKX закрыт рынок — 7 · цена хуже 0,6 % от его входа — ждали — 1").isVisible());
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

  test("трейдер вышел, копия в плюсе — вкладка говорит, что бот закрывает лимитом", async () => {
    const [open0] = LIVE["opens"] as Record<string, unknown>[];
    const leaving = { ...open0, exit_why: "трейдер вышел", exit_maker: true };
    const { ctx, page, errors } = await open({ owner: true, live: { ...LIVE, opens: [leaving] } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Закрываем лимитом", { exact: true }).waitFor();
    assert.ok(await screen.getByText(/трейдер вышел — копия в плюсе: бот закрывает позицию лимитом .* не исполнится за 20 с — остаток по рынку/).isVisible());
    assert.equal(await screen.getByText("Закрываем по рынку", { exact: true }).count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("нажатие на трейдера на сутки — всё о нём: отбор, сейчас, профиль Hyperliquid, наши сделки", async () => {
    const w = "0xb1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0";
    const detail = {
      ok: true, wallet: w, kept: null, ours: { trades: 0, wins: 0, net: 0 }, trades: [],
      card: { trades: 14, wins: 14, pnl: 5230.5, hold_h: 6.5, first: (T - 20 * 86400) * 1000, days: 9, entries: 7, liq: 0,
              plus: 5300, minus: 69.5, deps: 0, acct: 20000, roi: 26.2 },
      now: { at: (T - 60) * 1000, acct: 21000, pos: [["BTC", 0.5, 100000, 10, 5000, false, 125.5, 91000, 50000]] },
      profile: {
        at: (T - 3600) * 1000, perp: { main: { acct: 21000, ntl: 50000, margin: 5000, withdrawable: 16000,
          pos: [["BTC", 0.5, 100000, 50000, 125.5, 2.5, 91000, false, 10, 5000, -3.5]] } },
        spot: [["HYPE", 10, 0, 300]], portfolio: { month: { acct: 21000, pnl: 4100, vlm: 900000 } },
        fills: { n: 1500, from: (T - 40 * 86400) * 1000, to: (T - 600) * 1000, closes: 700, wins: 690, win_pct: 98.6, pnl: 7000,
                 fees: 350, volume: 2.5e7, liq: 0, coins: [["BTC", 900, 5000]] },
        orders: [["BTC", "sell", 0.5, 90000, 90500, "Stop Market", true]], stake: { delegated: 12.5, undelegated: 0, totalPendingWithdrawal: 0 },
      },
    };
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE, trader: { [w]: detail } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText(/нажмите — всё о нём/).first().click();
    await screen.getByText(/Отбор: его сделки за 30 дней/).waitFor();
    assert.ok(asked.includes(`GET trader ${w}`), "запрос — по кошельку");
    for (const text of [w, /заходов 7 в 9 разных сутках/, /профит-фактор 76\.26/, /Сейчас на Hyperliquid/, /ликвидация 91/,
                        /Профиль Hyperliquid \(снят/, /Фьючерсы \(основная площадка\)/, /HYPE 10, вложено \$300/, "Стейкинг HYPE",
                        "Месяц", /1500 сделок/, /винрейт 98[,.]6/, /BTC 900/, /Открытые ордера и стопы: 1/, /Stop Market/,
                        "С нами на вашем счёте"]) {
      assert.ok(await screen.getByText(text).first().isVisible(), String(text));
    }
    await screen.getByText(/· скрыть/).first().click();
    assert.equal(await screen.getByText(/Отбор: его сделки за 30 дней/).count(), 0, "второе нажатие — свернуть");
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

  test("вкладка обновляется сама раз в 30 секунд; вписанный ключ друга не сбрасывается", async () => {
    const friend = { id: "0a1b2c3d", name: "Саша", on: false, alive: true, equity: 100, opens: 0, trades: 0, net: 0,
      error: "", simulated: false };
    const o: Opts = { owner: true, live: LIVE, accounts: [friend], timers: true };
    const { ctx, page, errors, asked } = await open(o);
    // Часы — на паузе до открытия вкладки: её таймер отсчитывает 30 секунд
    // только по runFor, а не по реальному времени теста (иначе на медленной
    // машине клики и ввод ключа добавляли к 29 секундам ещё секунду).
    await page.clock.pauseAt(await page.evaluate(() => Date.now()) + 1_000);
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    const sasha = screen.locator(".at-acc", { hasText: "Саша" });
    await sasha.getByText("Остановлен", { exact: true }).waitFor();
    const gets = () => asked.filter((u) => u === `${base}/api/owner/autotrade`).length;
    const before = gets();
    await sasha.getByRole("button", { name: "Заменить ключ" }).click();
    await sasha.getByLabel("Secret key", { exact: true }).fill("sk-x");
    friend.on = true;   // на сервере друга включили (другая вкладка, «Старт всем»)
    await page.clock.runFor(29_000);
    assert.equal(gets(), before, "раньше 30 секунд — не спрашиваем");
    await page.clock.runFor(1_000);
    await sasha.getByText("Включён", { exact: true }).waitFor();
    assert.equal(gets(), before + 1);
    assert.equal(await sasha.getByLabel("Secret key", { exact: true }).inputValue(), "sk-x", "форма не сброшена");
    // Правила отбора — без повторов (прежде два правила стояли в тексте дважды).
    const rules = await screen.getByText(/счёт в убытке пополняли/).first().textContent() ?? "";
    assert.equal(rules.split("счёт в убытке пополняли").length - 1, 1, rules);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("свернули приложение — экран не отваливается: прежние данные, «нет связи», потом само", async () => {
    const o: Opts = { owner: true, live: LIVE, timers: true };
    const { ctx, page, errors, asked } = await open(o);
    await page.clock.pauseAt(await page.evaluate(() => Date.now()) + 1_000);
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Статистика реальной торговли").waitFor();
    const gets = () => asked.filter((u) => u === `${base}/api/owner/autotrade`).length;
    // Свернули (Telegram в фоне): запросов нет, сколько бы ни прошло.
    const hide = (hidden: boolean) => page.evaluate((h) => {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => h });
      document.dispatchEvent(new Event("visibilitychange"));
    }, hidden);
    await hide(true);
    const before = gets();
    await page.clock.runFor(95_000);
    assert.equal(gets(), before, "в фоне — не спрашиваем");
    // Развернули — сразу свежее; сервер в этот раз не ответил — экран тот же, строка «нет связи».
    o.reply = "404";
    await hide(false);
    await screen.getByText("Нет связи с сервером", { exact: true }).waitFor();
    assert.equal(gets(), before + 1, "развернули — сразу запрос");
    assert.ok(await screen.getByText("Статистика реальной торговли").isVisible(), "прежние данные — на месте");
    assert.equal(await screen.getByText("Нет доступа или нет связи с сервером").count(), 0);
    // Сервер снова отвечает — строка уходит сама.
    o.reply = "ok";
    await page.clock.runFor(30_000);
    await screen.getByText("Нет связи с сервером", { exact: true }).waitFor({ state: "detached" });
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("первая загрузка не удалась — «Повторить» (и в «Бэктесте»)", async () => {
    for (const tab of ["Автоторговля", "Бэктест"]) {
      const o: Opts = { owner: true, live: LIVE, reply: "404" };
      const { ctx, page, errors } = await open(o);
      await page.locator(".drawer-row", { hasText: tab }).click();
      const screen = page.locator(".sheet .screen");
      await screen.getByText("Нет доступа или нет связи с сервером").waitFor();
      o.reply = "ok";
      await screen.getByRole("button", { name: "Повторить" }).click();
      await screen.getByText(tab === "Бэктест" ? "Бэктест: общая статистика" : "Статистика реальной торговли").waitFor();
      assert.deepEqual(errors, [], tab);
      await ctx.close();
    }
  });

  test("друг: статистика и история сделок — разворотом под ним", async () => {
    const w = `0x${"c".repeat(40)}`;
    const friend = { id: "0a1b2c3d", name: "Саша", on: true, alive: true, equity: 1200, opens: 1, trades: 35, net: 41.5,
      error: "", simulated: false };
    const trades = Array.from({ length: 35 }, (_, i) => ({ coin: "BTC", inst: "BTC-USDT-SWAP", side: i % 2 ? -1 : 1,
      opened: (T - 86_400 + i * 60) * 1000, closed: (T - 86_400 + i * 60 + 30) * 1000, px_in: 100_000, px_out: 101_000,
      pnl: i === 34 ? -7.25 : 1.5, why: "трейдер вышел", wallet: w }));
    const detail = { ok: true, id: friend.id, equity_curve: [[(T - 3600) * 1000, 1], [T * 1000, 41.5]],
      stats: { trades: 35, win_pct: 97.1, net: 41.5, avg_win: 1.5, avg_loss: -7.25, pf: 7.03, max_dd: 7.25, per_day: 35,
        fees: -3.2, funding: 0.4 },
      trades, opens: [{ coin: "ETH", inst: "ETH-USDT-SWAP", side: -1, opened: (T - 600) * 1000, px: 3000, notional: 300,
        upl: -2.5, mark: 3100, liq: 3255, lev: 10, slot: 1, td: "cross", wallet: w }], events: ["вход ETH-USDT-SWAP шорт по рынку"] };
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE, accounts: [friend],
      detail: { [friend.id]: detail } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    const sasha = screen.locator(".at-acc", { hasText: "Саша" });
    await sasha.getByText("Включён", { exact: true }).waitFor();
    assert.ok(!asked.some((u) => u.startsWith("GET account")), "свёрнут — не спрашиваем");
    await sasha.getByRole("button", { name: "Статистика" }).click();
    const box = sasha.locator(".at-detail");
    await box.getByText("История сделок: 35").waitFor();
    assert.ok(await box.getByText(/^97[.,]1\s?%$/).isVisible(), await box.innerText());
    assert.deepEqual(asked.filter((u) => u.startsWith("GET account")), [`GET account ${friend.id}`]);
    assert.ok(await box.getByText("35 сделок · 35 в день").isVisible(), "итог и сделок");
    assert.ok(await box.getByText("Позиции бота: 1").isVisible());
    assert.ok(await box.getByText(/ETH · шорт/).isVisible(), "позиция бота на его счёте");
    assert.ok(await box.getByText(/сейчас 3\s100 · ⚠ ликвидация 3\s255 — до неё 5\.0%/).isVisible(),
      "где ликвидация позиции друга и сколько до неё (близко — с предупреждением)");
    assert.ok(await box.getByText("История сделок: 35").isVisible());
    assert.equal(await box.getByText(/трейдер вышел · трейдер 0xcccccccc…/).count(), 30, "первые 30, новые сверху");
    assert.match(await box.locator(".row").filter({ hasText: "трейдер вышел" }).first().innerText(), /7[.,]25/,
      "последняя сделка — сверху");
    await box.getByRole("button", { name: "Показать ещё (5)" }).click();
    assert.equal(await box.getByText(/трейдер вышел · трейдер 0xcccccccc…/).count(), 35);
    assert.ok(await box.getByText("вход ETH-USDT-SWAP шорт по рынку").isVisible(), "журнал бота по его счёту");
    await sasha.getByRole("button", { name: "Скрыть" }).click();
    assert.equal(await sasha.locator(".at-detail").count(), 0, "свернули");
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сохранённые трейдеры: статистика, удалить — только второй кнопкой", async () => {
    const w = `0x${"a".repeat(40)}`;
    const kept = [{ wallet: w, trades: 9, wins: 8, pnl: 42.5, accounts: 2, since: (T - 5 * 86_400) * 1000 }];
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE, kept });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByRole("heading", { name: "Сохранённые трейдеры — торгуем только с ними" }).waitFor();
    const row = screen.locator(".at-acc", { hasText: "0xaaaaaaaa…" });
    assert.ok(await row.getByText(/9 сделок с нами, в плюс 8 \(89%\) · на 2 счетах · сохранён с /).isVisible(),
      "статистика с ним");
    assert.ok(await screen.getByText("Сохранено: 1").isVisible());
    await row.getByRole("button", { name: "Удалить" }).click();
    assert.ok(!asked.some((u) => u.startsWith("POST kept/remove")), "одно нажатие — не удаляет");
    await row.getByRole("button", { name: "Точно удалить?" }).click();
    await screen.getByText("Сохранённых пока нет — бот не входит").waitFor();
    assert.ok(asked.includes(`POST kept/remove {"wallet":"${w}"}`), asked.join("\n"));
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сохранить из кандидатов — уходит в свой список сохранённых; у сохранённого — всё о нём", async () => {
    const w = "0xb1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0";
    const detail = { ok: true, wallet: w, card: { trades: 14, wins: 14, pnl: 5230.5 }, now: null, profile: null, kept: null,
                     ours: { trades: 0, wins: 0, net: 0 }, trades: [] };
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE, trader: { [w]: detail } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Сохранённых пока нет — бот не входит").waitFor();
    await screen.getByRole("button", { name: "В сохранённые" }).first().click();
    await screen.getByText(/сделок с нами пока нет · сохранён с/).waitFor();
    assert.ok(asked.includes(`POST kept/add {"wallet":"${w}"}`), asked.join("\n"));
    assert.equal(await screen.locator(".at-cand", { hasText: "0xb1c2d3e4…" }).count(), 0, "сохранённый — не в кандидатах");
    assert.equal(await screen.locator(".at-cand").count(), 1);
    assert.ok(await screen.getByText("Кандидаты — отобраны фильтром на сутки: 1 из 840").isVisible());
    assert.ok(await screen.getByText(/из отобранных уже в сохранённых 1 — они в своём списке/).isVisible());
    await screen.getByRole("button", { name: "В сохранённые" }).click();
    await screen.getByText("Новых кандидатов нет — все отобранные уже в сохранённых").waitFor();
    assert.equal(await screen.getByText("Сохранено: 2").count(), 1);
    const row = screen.locator(".at-acc", { hasText: "0xb1c2d3e4…" });
    await row.getByText(/сделок с нами пока нет · сохранён с/).click();
    await row.getByText(/Отбор: его сделки за 30 дней/).waitFor();
    assert.ok(await row.getByText("Профиль Hyperliquid ещё не снят").isVisible(), "разворот сохранённого — всё о нём");
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("бан кандидата — второй кнопкой; пропадает из отобранных; снять бан — в списке забаненных", async () => {
    const w = "0xb1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0";
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    const cand = screen.getByRole("button", { name: /0xb1c2d3e4…/ });
    await cand.waitFor();
    assert.equal(await screen.getByText(/Забанено:/).count(), 0, "бана нет — и списка нет");
    await screen.getByRole("button", { name: "В бан" }).first().click();
    assert.ok(!asked.some((u) => u.startsWith("POST kept/ban")), "одно нажатие — не банит");
    await screen.getByRole("button", { name: "Точно в бан?" }).click();
    await screen.getByText("Забанено: 1").waitFor();
    assert.ok(asked.includes(`POST kept/ban {"wallet":"${w}"}`), asked.join("\n"));
    assert.equal(await cand.count(), 0, "забаненный — не в отобранных");
    await screen.getByText("Забанено: 1").click();
    await screen.getByRole("button", { name: "Снять бан" }).click();
    await cand.waitFor();
    assert.ok(asked.includes(`POST kept/unban {"wallet":"${w}"}`), asked.join("\n"));
    assert.equal(await screen.getByText(/Забанено:/).count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("бэктест — сделки отобранных трейдеров на боте и ход пересчёта", async () => {
    const { ctx, page, errors } = await open({ owner: true, running: true,
      progress: "повтор: 40 % (400 000 из 1 000 000 сделок трейдеров), сделок 3, запросов к OKX 120" });
    await page.locator(".drawer-row", { hasText: "Бэктест" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText(/повтор: 40 % \(400 000 из 1 000 000 сделок трейдеров\)/).waitFor();
    assert.ok(await screen.getByText(/сделки отобранных трейдеров, наложенные на бота, как будто он зашёл с каждым в каждую сделку: трейдеры — кандидаты фильтра на каждые сутки \(по их сделкам за 30 дней до этих суток, без забаненных вами\) и ваши сохранённые, за период — все их сделки; отбор: винрейт от 95 %, ROI от 10 %/).first().isVisible());
    assert.ok(await screen.getByText(/сделки из базы на нашей модели: каждая его новая позиция — наша \(кроме неликвидной крипты: оборот OKX за прошлые сутки меньше 3 млн \$; вход — не больше 0,1 % оборота\), по его цене в момент его сделки; у каждого трейдера — своё стойло \(треть капитала\), все его позиции — в нём, в его пропорциях, вместе не больше стойла: кросс — его капитал — половина стойла \(вторая — запас\), изолированная — его доля капитала \(до половины стойла\) и плечо \(до 5×\); каждый его долив \(пока маржа позиции меньше половины стойла\) и каждое частичное закрытие — по его цене, закрыл 90 % и больше — закрываем всё по его цене; он ликвидирован — выходим по его цене; своей ликвидации нет — выходим с ним, а на кроссе — и по стоп-крану \(убыток его копий больше половины стойла \+ 10 %\); каждая сделка — тейкер; затраты — комиссия OKX и фандинг\. Живой бот видит позицию на опросе по кругу, ждёт цену не хуже 0,6 % до 10 минут и ведёт не больше 3 трейдеров разом/).first().isVisible());
    assert.ok(await screen.getByText("Трейдеров", { exact: true }).isVisible());
    assert.ok(await screen.getByText(/отбор — на каждые сутки периода, как у бота: по их сделкам за 30 дней до этих суток, без будущего; в последние сутки \(.*\) — столько, в среднем за сутки — /).isVisible(), "трейдеры — как у бота");
    assert.ok(await screen.getByText("Наш итог по трейдерам").isVisible());
    assert.ok(await screen.getByText("Трейдеры бэктеста (отбор последних суток)").isVisible());
    assert.ok(await screen.getByText("0xb1c2d3e4…").first().isVisible());
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(wide <= 0, `шире экрана на ${wide}px`);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("из «Автоторговли» — строкой в бэктест; «Пересчитать сейчас» — и при «Стопе»", async () => {
    const { ctx, page, errors, asked } = await open({ owner: true, on: false });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    await page.locator(".sheet .screen").getByText("Остановлен", { exact: true }).waitFor();
    await page.locator(".sheet .screen").getByText("Бэктест", { exact: true }).click();
    const bt = page.locator(".sheet .screen").last();
    await bt.getByText("Бэктест: общая статистика").waitFor();
    const run = bt.getByRole("button", { name: "Пересчитать сейчас" });
    assert.ok(await run.isEnabled(), "пересчёт — и при «Стопе»");
    await run.click();
    await page.getByText(/Пересчёт запущен/).waitFor();
    assert.ok(asked.includes("POST run"), asked.join("\n"));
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
