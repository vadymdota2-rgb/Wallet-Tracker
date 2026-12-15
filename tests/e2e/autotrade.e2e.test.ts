/*
 * «Автоторговля» — закрытая вкладка владельца в настоящем браузере.
 *
 * Владельцу (me.owner) — пункт в меню и экран реальной торговли (образец —
 * tests/fixtures/autotrade_live.json, синтетика); бэктеста нет. Остальным —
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
  accounts?: Record<string, unknown>[];
  timers?: boolean; kept?: Record<string, unknown>[]; detail?: Record<string, Record<string, unknown>>;
  trader?: Record<string, Record<string, unknown>>; banned?: { wallet: string; at: number }[];
  bitget?: { on: boolean; live: Record<string, unknown> | null } }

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
    ok: true, on, live: o.live ?? null, ...(o.accounts ? { accounts: o.accounts } : {}),
    ...(o.kept ? { kept: o.kept } : {}), ...(o.banned ? { banned: o.banned } : {}), ...(o.bitget ? { bitget: o.bitget } : {}),
    ...(o.live && o.banned ? { live: { ...o.live, leaders: { ...(o.live["leaders"] as Record<string, unknown>),
      top: ((o.live["leaders"] as Record<string, unknown>)["top"] as { wallet: string }[])
        .filter((t) => !o.banned?.some((b) => b.wallet === t.wallet)) } } } : {}) });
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
  // Портфель элитного трейдера Bitget (wt_autotrade.bitget_cmd): свой «Старт»/«Стоп».
  for (const [path, value] of [["start", true], ["stop", false]] as const) {
    await ctx.route(`${base}/api/owner/autotrade/bitget/${path}`, (r) => {
      asked.push(`POST bitget/${path}`);
      if (o.bitget) o.bitget.on = value;
      return r.fulfill({ contentType: "application/json", body: o.bitget ? reply() : '{"ok":false,"error":"no_bitget"}' });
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
    o.kept = [...(o.kept ?? []), { wallet: body["wallet"], trades: 0, wins: 0, pnl: 0, accounts: 0, since: T * 1000 }];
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

  test("«Старт» и «Стоп» переключают модуль", async () => {
    const { ctx, page, errors, asked } = await open({ owner: true, on: false });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Остановлен", { exact: true }).waitFor();
    const start = screen.getByRole("button", { name: "Старт", exact: true });
    const stop = screen.getByRole("button", { name: "Стоп", exact: true });
    assert.ok(await stop.isDisabled());
    // Бэктеста нет (удалён 06.12.2026): ни строки, ни кнопки, ни пункта меню.
    for (const s of ["Бэктест", "Пересчитать сейчас", "Бэктест: общая статистика"]) {
      assert.equal(await screen.getByText(s, { exact: true }).count(), 0, s);
    }
    assert.equal(await page.locator(".drawer-row", { hasText: "Бэктест" }).count(), 0);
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
      "все 3 стойла заняты — 4 · цена хуже 0,7 % от его входа — ждали — 3 · трейдер уже закрыл позицию — 3"]) {
      assert.ok(await screen.getByText(s).first().isVisible(), s);
    }
    assert.equal(await screen.getByText("OKX не принимает ордера бота").count(), 0, "ключ в порядке — плашки нет");
    assert.ok(await screen.getByText(/копирование трейдеров: торгуем только с сохранёнными \(их выбираете вы из кандидатов — отобранных фильтром — или добавляете по адресу\); фильтр: полгода истории — от 25 закрытых позиций за 180 дней, .*умение доказано — дефлированный Шарп от 50 % .*порядок — по умению; список — раз в сутки; забаненных вами кандидатов не показываем и не опрашиваем/).isVisible());
    assert.ok(await screen.getByText(/прямо с Hyperliquid по кругу, пять трейдеров в минуту \(основная площадка и xyz\) — входы только по Hyperliquid, не по базе бота: последний — 0xc9d8e7f6….*; с открытыми копиями — 2: мимо круга, каждые 30 с \(тот же ответ ведёт и копии\)/).isVisible(),
      "опрос по кругу и трейдеры с копиями — мимо круга");
    assert.ok(await screen.getByText(/^Сокет Hyperliquid на связи: сделки первых 7 по номеру видны сразу \(последняя — .+\); по кругу — только остальные, прямо с Hyperliquid по кругу/).isVisible(),
      "WebSocket Hyperliquid — на связи, сделки сразу");
    assert.ok(await screen.getByText(/сигналы — только с Hyperliquid: сделки первых 10 сохранённых по номеру — по сокету сразу, остальных — по кругу, пять в минуту \(сокет без связи — по кругу все; база бота — только для отбора трейдеров\); три стойла по трети капитала, одно — на трейдера, по одной позиции на бумагу: трейдер открыл позицию — бот занимает свободное стойло \(его следующие позиции — в том же стойле, вместе не больше стойла\) и входит в ту же сторону рыночным ордером, когда цена не хуже 0,7 % от его цены входа \(цена хуже — ждём до 10 минут за всеми трейдерами сразу\); неликвидную крипту не берём — оборот монеты на OKX за сутки от 3 млн \$, а вход по рынку — не больше 0,1 % этого оборота \(больше — урезаем; акции и золото xyz — без этого правила\); для сигнала стойло — как весь депозит: маржа — как у него: изолированная — та же доля стойла, какую он вложил в позицию от своего капитала, но не больше половины стойла, плечо — его, но не выше 5× \(он доложил маржу в позицию — докладываем и мы, до половины стойла\); кросс — и у нас кросс, а весь его капитал — половина стойла \(вторая — запас против ликвидации; позиция — половина стойла × его позиция \/ его капитал, не больше 5 стойл; ликвидацию держит весь счёт\); последняя его сделка в стойле закрылась — стойло свободно; держим, сколько держит он \(выхода по времени нет\); дальше — как он: долил — доливаем в его пропорции, пока маржа позиции меньше половины её стойла \(дальше не усредняем\), закрыл часть — закрываем ту же долю; доливы и частичные закрытия — лимитным ордером по своей стороне стакана \(комиссия мейкера меньше\), не исполнился за 20 секунд — переставляем по новой цене, пока не исполнится; закрыл 90 % позиции и больше — закрываем всё/).isVisible());
    // Копия трейдера: своего тейка и стопа нет — повторяем за ним.
    assert.ok(await screen.getByText(/· трейдер 0xb1c2d3e4….*· плечо 5× · маржа 6\.17% капитала \(изолированная\) · стойло \$4/).first().isVisible(), "трейдер, плечо и изолированная маржа позиции");
    assert.ok(await screen.getByText(/вместе с трейдером 0xb1c2d3e4…: его позицию проверяем раз в 30 секунд — сработал его тейк или стоп, закрыл часть, долил — мы так же: лимитом по стакану/).isVisible());
    assert.ok(await screen.getByText(/зеркало по времени: его позиция — раз в 30 секунд с Hyperliquid, его тейки и стопы повторяем сразу, как сработали; своего тейка и стопа нет; стоп-кран: убыток всех кросс-копий трейдера больше половины стойла \+ 10 % \(столько дала бы его полная ликвидация\) — зеркало сломано, закрываем их по рынку; вы удалили или забанили трейдера, а его копия у счёта открыта — ведём её до конца, новых его позиций не берём/).isVisible());
    // Трейдеры на сутки.
    assert.ok(await screen.getByText("Кандидаты — отобраны фильтром на сутки: 3 из 840").isVisible(),
      "3 отобраны по базе − 1 отсеян по Hyperliquid + 1 найден среди пограничных");
    // Отбор по шагам — какое правило сколько отсеяло.
    assert.ok(await screen.getByText("Отбор трейдеров по шагам").isVisible());
    assert.ok(await screen.getByText("умение доказано: дефлированный Шарп от 50 %", { exact: true }).isVisible());
    assert.equal(await screen.getByText("винрейт от 95 %", { exact: true }).count(), 0, "винрейт — не правило (11.12.2026)");
    assert.ok(await screen.getByText("Без правила «торгует от 60 дней»").isVisible());
    assert.ok(await screen.getByText("Без правила «не усредняет убытки: доливал в минус реже чем в каждой третьей позиции»").isVisible());
    assert.ok(await screen.getByText("копия входит примерно через минуту — короткие позиции мы не успеем повторить · осталось после этого правила и всех выше").isVisible(),
      "у строки воронки — что проверяет правило");
    assert.ok(await screen.getByText("за 180 дней до начала суток; пороги — сита базы, мягче сверки с Hyperliquid (она — строгая)").isVisible());
    assert.ok(await screen.getByText("столько было бы трейдеров, если снять только его").first().isVisible());
    assert.ok(await screen.getByText("Отобрано фильтром на сутки", { exact: true }).isVisible(), "сколько отобрано — строкой у бота");
    assert.ok(await screen.getByText(/^полгода истории — от 25 закрытых позиций за 180 дней.*порядок — по умению — из 840 трейдеров с закрытиями; список — раз в сутки/).isVisible());
    assert.ok(await screen.getByText(/^31 позиций за 180 дней · умение 87% · ход в его пользу \+0,84% за позицию · ROI \+41,2% · худшая позиция −6,3% капитала · в плюс 14 из 14 закрытий \(100%\) · самая долгая позиция 6.5 ч/).first().isVisible(),
      "кандидат: позиции за полгода, умение, ход, ROI, худшая позиция");
    assert.ok(await screen.getByText(/похож на 0xa1a2a3a4… — вместе один трейдер с двойным риском/).first().isVisible(), "близнец — с пометкой");
    // Сверка с Hyperliquid — главная перед сохранением (13.12.2026): пройдена, идёт, не пройдена — не в кандидатах.
    assert.ok(await screen.getByText(/самая долгая позиция 6.5 ч · сверка с Hyperliquid пройдена: все правила по всем его сделкам — цифры оттуда/).first().isVisible());
    assert.ok(await screen.getByText(/ · сверка с Hyperliquid идёт — пока цифры базы бота, сохранить — после сверки/).first().isVisible());
    assert.ok(await screen.getByText("Сверка с Hyperliquid — главная перед сохранением").isVisible());
    assert.ok(await screen.getByText("база бота — сито (её пороги можно ослабить), сверка — все правила по всем его сделкам и пополнениям счёта на "
      + "Hyperliquid за 180 дней, строго, ничего не ослабляется: пройдена — всё проверено и всё прошёл; не прошёл или проверить "
      + "нельзя — нет в кандидатах. Пройдена у 1, идёт у 1, не пройдена у 1").isVisible());
    assert.ok(await screen.getByText("Сверка не пройдена: 0x27a3144d…").isVisible());
    assert.ok(await screen.getByText("по его сделкам на Hyperliquid: без ликвидаций; профит-фактор от 1,5 · нажмите — всё о нём").isVisible());
    // Не прошедшие сверку — сразу под кандидатами, своим списком; пограничные — тоже, по одному (13.12.2026).
    assert.ok(await screen.getByRole("heading", { name: "Не прошли сверку с Hyperliquid" }).isVisible());
    assert.ok(await screen.getByText("Сверка не пройдена: 0x1a2b3c4d…").isVisible());
    assert.ok(await screen.getByText("пограничный — по базе не прошёл «от 25 закрытых позиций за 180 дней»; по его сделкам на Hyperliquid: "
      + "без ликвидаций; не проверить: торгует от 60 дней · нажмите — всё о нём").isVisible(), "пограничный, не прошедший сверку, — с причинами");
    assert.equal(await screen.locator(".row", { hasText: "0x27a3144d…" }).filter({ hasText: "В сохранённые" }).count(), 0,
      "не прошедшего сверку нет в кандидатах — его строка только под «Не прошли сверку»");
    const waiting = screen.locator(".at-cand", { hasText: "сверка с Hyperliquid идёт" });
    assert.equal(await waiting.getByRole("button", { name: "В сохранённые", exact: true }).count(), 0, "сверка идёт — сохранить нельзя");
    assert.ok(await waiting.getByRole("button", { name: "Сохранить — после сверки", exact: true }).isDisabled());
    assert.ok(await screen.getByText(/ · сверка с Hyperliquid пройдена — найден среди пограничных: в базе бота данных мало, не прошёл «от 25 закрытых позиций за 180 дней»/).isVisible(),
      "найденный среди пограничных — с пометкой");
    assert.ok(await screen.getByText("Пограничные — найдены по полным сделкам Hyperliquid").isVisible());
    assert.ok(await screen.getByText("не прошли по базе одно правило о количестве данных (позиций, возраст, активность) — проверены всеми правилами "
      + "по полным сделкам: из 3 прошли 1 — они в кандидатах с пометкой; ещё проверяются 1").isVisible());
    await screen.getByText("Сверка не пройдена: 0x27a3144d…").click();
    await screen.getByText(/по его сделкам на Hyperliquid: без ликвидаций; профит-фактор от 1,5 · скрыть/).waitFor();
    await screen.getByText("О трейдере пока ничего нет").first().waitFor();   // разворот грузится с сервера — ждём, не гонка (CI 13.12.2026)
    assert.ok(await screen.getByText("О трейдере пока ничего нет").first().isVisible(), "отсеянный — по нажатию его разворот");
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
    assert.ok(await screen.getByText("ключу OKX закрыт рынок — 7 · цена хуже 0,7 % от его входа — ждали — 1").isVisible());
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
              plus: 5300, minus: 69.5, deps: 0, acct: 20000, roi: 26.2, last: (T - 2 * 86400) * 1000, short: 12.5, edge: 0.84,
              worst: 6.3, down: 2, turn: 1.4, sr: 0.214, dsr: 87.4 },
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
    await screen.getByText(/Отбор: его позиции за 180 дней/).waitFor();
    assert.ok(asked.includes(`GET trader ${w}`), "запрос — по кошельку");
    for (const text of [w, /позиций 7 в 9 разных сутках/, /профит-фактор 76\.26/,
                        /умение 87% \(Шарп за день 0\.214\); ход в его пользу \+0,84% за позицию/,
                        /худшая позиция −6,3% капитала; коротких \(до 20 минут\) 13%; доливал в минус в 2 позициях; оборот 1\.4 капитала в сутки/, /Сейчас на Hyperliquid/, /ликвидация 91/,
                        /Профиль Hyperliquid \(снят/, /Фьючерсы \(основная площадка\)/, /HYPE 10, вложено \$300/, "Стейкинг HYPE",
                        "Месяц", /1500 сделок/, /винрейт 98[,.]6/, /BTC 900/, /Открытые ордера и стопы: 1/, /Stop Market/,
                        "С нами на вашем счёте"]) {
      assert.ok(await screen.getByText(text).first().isVisible(), String(text));
    }
    await screen.getByText(/· скрыть/).first().click();
    assert.equal(await screen.getByText(/Отбор: его позиции за 180 дней/).count(), 0, "второе нажатие — свернуть");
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

  test("первая загрузка не удалась — «Повторить»", async () => {
    for (const tab of ["Автоторговля"]) {
      const o: Opts = { owner: true, live: LIVE, reply: "404" };
      const { ctx, page, errors } = await open(o);
      await page.locator(".drawer-row", { hasText: tab }).click();
      const screen = page.locator(".sheet .screen");
      await screen.getByText("Нет доступа или нет связи с сервером").waitFor();
      o.reply = "ok";
      await screen.getByRole("button", { name: "Повторить" }).click();
      await screen.getByText("Статистика реальной торговли").waitFor();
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
    const kept = [{ wallet: w, trades: 9, wins: 8, pnl: 42.5, accounts: 2, since: (T - 5 * 86_400) * 1000,
                    last: (T - 26 * 3600) * 1000, first: (T - 412 * 86_400 - 3600) * 1000,
                    perp: { closes: 1219, wr: 97.3, from: Date.UTC(2025, 6, 18, 12), roi: 116.1, pf: null, place: 1, loss: false },
                    card: { trades: 40, wins: 30, pnl: 120.5, entries: 40, dsr: 61.5, edge: 0.8, roi: 12.5, worst: 3.1, short: 70, deposits: 2,
                            fails: ["не скальпер: позиций короче 20 минут — меньше 50 %"],
                            unsure: ["от 25 закрытых позиций за 180 дней", "торгует от 60 дней"],
                            day: Date.UTC(2026, 11, 12), from: Date.UTC(2026, 11, 10), capped: true } }];
    const detail = { ok: true, wallet: w, card: kept[0]!.card, now: null, profile: null, kept: kept[0],
                     ours: { trades: 9, wins: 8, net: 42.5 }, trades: [] };
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE, kept, trader: { [w]: detail } });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByRole("heading", { name: "Сохранённые трейдеры — торгуем только с ними" }).waitFor();
    const row = screen.locator(".at-acc", { hasText: "0xaaaaaaaa…" });
    assert.ok(await row.getByText(/9 сделок с нами, в плюс 8 \(89%\) · на 2 счетах · сохранён с /).isVisible(),
      "статистика с ним");
    assert.ok(await screen.getByText("Сохранено: 1").isVisible());
    assert.ok(await row.getByText("#1 · 0xaaaaaaaa…").isVisible(), "место в рейтинге по фьючерсам");
    assert.ok(await row.getByText(/^фьючерсы за всё время \(с 18 июл\. 2025 г\.\): винрейт 97,3% \(1219 закрытий\) · ROI \+116% · профит-фактор ∞ · 9 сделок с нами/).isVisible(),
      "винрейт, ROI и профит-фактор по фьючерсам");
    assert.ok(await screen.getByText(/порядок — рейтинг по их фьючерсам на Hyperliquid за весь период/).isVisible());
    assert.equal(await row.getByText("✓ #1 · 0xaaaaaaaa…").count(), 0, "сверку не прошёл — без галочки");
    assert.ok(await row.getByText("сверка с Hyperliquid не пройдена 12 дек. · "
      + "отбор по Hyperliquid за 2 дня из 180 (Hyperliquid хранит последние 10 000 сделок — сделки с 10 дек.): "
      + "40 позиций · умение 62% · ход в его пользу +0,80% за позицию · "
      + "ROI +12,5% · худшая позиция −3,1% капитала · коротких (до 20 минут) 70% · "
      + "не прошёл бы: не скальпер: позиций короче 20 минут — меньше 50 % · "
      + "не проверить по этим данным: от 25 закрытых позиций за 180 дней; торгует от 60 дней · "
      + "последняя его сделка — 1 д 2 ч назад · счёту 412 дней (от первой фьючерсной сделки)").isVisible(),
      "карточка отбора по Hyperliquid, последняя сделка трейдера и сколько дней счёту");
    await row.getByText("#1 · 0xaaaaaaaa…").click();
    const box = row.locator(".at-detail");
    await box.getByText(/^Отбор: его позиции за 2 дня из 180 \(Hyperliquid хранит последние 10 000 сделок — сделки с 10 дек\.\), по сделкам с Hyperliquid$/).waitFor();
    assert.ok(await box.getByText(/позиций 40 .*умение 62%/).isVisible(), "в развороте — вся карточка");
    assert.ok(await box.getByText(/пополнений счёта за окно 2 \(по истории счёта Hyperliquid\)/).isVisible(), "пополнения — по истории счёта");
    assert.ok(await box.getByText("Не прошёл бы отбор").isVisible());
    assert.ok(await box.getByText("не прошёл бы: не скальпер: позиций короче 20 минут — меньше 50 % · не проверить по этим данным: "
      + "от 25 закрытых позиций за 180 дней; торгует от 60 дней · на сутки 12 дек. 2026 г.").isVisible());
    await row.getByRole("button", { name: "Удалить" }).click();
    assert.ok(!asked.some((u) => u.startsWith("POST kept/remove")), "одно нажатие — не удаляет");
    await row.getByRole("button", { name: "Точно удалить?" }).click();
    await screen.getByText("Сохранённых пока нет — бот не входит").waitFor();
    assert.ok(asked.includes(`POST kept/remove {"wallet":"${w}"}`), asked.join("\n"));
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("портфель элитного трейдера Bitget: капитал, позиции, свой «Старт»/«Стоп» — отдельно от OKX", async () => {
    const bg = { ...LIVE, simulated: false, equity: 1234.5, error: "", alive: true };
    const bitget = { on: false, live: bg };
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE, bitget });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByRole("heading", { name: "Bitget — элитный трейдер (подписчики повторяют сделки)" }).waitFor();
    assert.ok(await screen.getByText("Капитал портфеля").isVisible());
    assert.ok(await screen.getByText(/^\$1[.,]2K$/).first().isVisible(), "капитал портфеля");
    assert.ok(await screen.getByText(/только кросс-маржа и элитные бумаги Bitget/).isVisible());
    assert.ok(await screen.getByText(/«Старт портфеля» — чтобы входил в сделки/).isVisible());
    await screen.getByRole("button", { name: "Старт портфеля" }).click();
    await screen.getByRole("button", { name: "Стоп портфеля" }).and(page.locator(":not([disabled])")).waitFor();
    assert.ok(asked.includes("POST bitget/start"), asked.join("\n"));
    assert.ok(!asked.includes("POST start"), "свой OKX — не тронут");
    await screen.getByRole("button", { name: "Стоп портфеля" }).click();
    await screen.getByRole("button", { name: "Старт портфеля" }).and(page.locator(":not([disabled])")).waitFor();
    assert.ok(asked.includes("POST bitget/stop"));
    assert.deepEqual(errors, []);
    await ctx.close();
    const none = await open({ owner: true, live: LIVE });
    await none.page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    await none.page.locator(".sheet .screen").getByText("Сохранённые трейдеры — торгуем только с ними").first().waitFor();
    assert.equal(await none.page.getByText(/Bitget — элитный трейдер/).count(), 0, "Bitget не подключали — блока нет");
    await none.ctx.close();
  });

  test("WebSocket Hyperliquid: нет связи — так и сказано; служба старее — строки нет", async () => {
    const scan = LIVE["scan"] as Record<string, unknown>;
    for (const [ws, text, extra] of [[{ on: false, users: 0, event: 0 }, /^Сокет Hyperliquid: нет связи — по кругу все; прямо с Hyperliquid/, {}],
                                     [{ on: true, users: 3, event: 0 }, /^Сокет Hyperliquid на связи: сделки первых 3 по номеру видны сразу; по кругу — только остальные, прямо/, {}],
                                     [{ on: true, users: 0, event: 0 }, /^Сокет Hyperliquid на связи, подтверждённых подписок пока нет — по кругу все; прямо/, {}],
                                     [{ on: true, users: 9, event: 0 }, /в круге никого — все сохранённые на сокете или с открытыми копиями/, { wallet: "", wallets: 0 }],
                                     [undefined, /^прямо с Hyperliquid по кругу/, {}]] as const) {
      const live = { ...LIVE, scan: { ...scan, ...extra, ...(ws ? { ws } : { ws: undefined }) } };
      const { ctx, page, errors } = await open({ owner: true, live });
      await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
      const screen = page.locator(".sheet .screen");
      await screen.getByText(text).waitFor();
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("кандидатов нет — сказано почему: сколько в сохранённых и сколько не прошли сверку", async () => {
    const leaders = LIVE["leaders"] as { top: { wallet: string }[]; count: number };
    const top0 = leaders.top[0]!;
    const kept = [{ wallet: top0.wallet, trades: 0, wins: 0, pnl: 0, accounts: 1, since: Date.UTC(2026, 11, 1), last: null, first: null, perp: null }];
    const live = { ...LIVE, leaders: { ...leaders, top: [top0], near_out: [] } };
    const { ctx, page, errors } = await open({ owner: true, live, kept });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText(`Новых кандидатов нет: отобрано по базе ${leaders.count} — 1 уже в сохранённых, `
      + "1 не прошли сверку с Hyperliquid — ниже, с причинами").waitFor();
    assert.ok(await screen.getByText("Сверка не пройдена: 0x27a3144d…").isVisible());
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сохранённые: прошёл сверку с Hyperliquid — галочка и дата сверки (один раз); не сверен — так и сказано", async () => {
    const T = Date.UTC(2026, 11, 12);
    const ok = `0x${"b".repeat(40)}`, fresh = `0x${"d".repeat(40)}`;
    const kept = [{ wallet: ok, trades: 0, wins: 0, pnl: 0, accounts: 1, since: T - 86_400_000, last: null, first: null, perp: null,
                    card: { trades: 40, wins: 30, pnl: 120.5, entries: 40, dsr: 61.5, roi: 12.5, fails: [], unsure: [], day: T } },
                  { wallet: fresh, trades: 0, wins: 0, pnl: 0, accounts: 1, since: T - 86_400_000, last: null, first: null, perp: null }];
    const { ctx, page, errors } = await open({ owner: true, live: LIVE, kept });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Сохранено: 2").waitFor();
    const good = screen.locator(".at-acc", { hasText: "0xbbbbbbbb…" });
    assert.ok(await good.getByText("✓ 0xbbbbbbbb…", { exact: true }).isVisible(), "прошёл сверку — галочка");
    assert.ok(await good.getByText(/^✓ сверка с Hyperliquid пройдена 12 дек\. · отбор по Hyperliquid за 180 дней: 40 позиций/).isVisible(),
      "когда сверен и когда следующая");
    assert.ok(await good.getByText(/· прошёл бы отбор · последняя его сделка — нет данных/).isVisible());
    const none = screen.locator(".at-acc", { hasText: "0xdddddddd…" });
    assert.ok(await none.getByText("0xdddddddd…", { exact: true }).isVisible(), "не сверен — без галочки");
    assert.ok(await none.getByText(/^сверка с Hyperliquid ещё не сделана — служба сверяет сама, один раз: обычно через несколько минут после сохранения · последняя/).isVisible());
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
    const cands = screen.locator(".at-cand:not(.at-out)");   // кандидаты; у не прошедших сверку — свои строки и кнопки
    await cands.getByRole("button", { name: "В сохранённые" }).first().click();
    await screen.getByText(/^фьючерсы: рейтинг — после истории сделок \(служба собирает её с Hyperliquid\) · сделок с нами пока нет · сохранён с/).waitFor();
    assert.ok(await screen.getByText("последняя его сделка — нет данных · возраст счёта — после профиля (служба снимает раз в сутки)").isVisible(),
      "нет данных — так и пишем");
    assert.ok(asked.includes(`POST kept/add {"wallet":"${w}"}`), asked.join("\n"));
    assert.equal(await screen.locator(".at-cand", { hasText: "0xb1c2d3e4…" }).count(), 0, "сохранённый — не в кандидатах");
    assert.equal(await cands.count(), 2, "у не прошедших сверку — свои строки, не кандидаты");
    assert.ok(await screen.getByText("Кандидаты — отобраны фильтром на сутки: 2 из 840").isVisible());
    assert.ok(await screen.getByText(/из отобранных уже в сохранённых 1 — они в своём списке/).isVisible());
    await cands.getByRole("button", { name: "В сохранённые" }).click();   // у прошедшего сверку — одна кнопка
    await screen.getByText("Сохранено: 2").waitFor();
    assert.equal(await cands.count(), 1, "остался тот, у кого сверка идёт");
    assert.equal(await cands.getByRole("button", { name: "В сохранённые", exact: true }).count(), 0, "сверка идёт — сохранить нельзя");
    assert.ok(await screen.getByRole("button", { name: "Сохранить — после сверки", exact: true }).isDisabled());
    const row = screen.locator(".at-acc", { hasText: "0xb1c2d3e4…" });
    await row.getByText(/сделок с нами пока нет · сохранён с/).click();
    await row.getByText(/Отбор: его позиции за 180 дней/).waitFor();
    assert.ok(await row.getByText("Профиль Hyperliquid ещё не снят").isVisible(), "разворот сохранённого — всё о нём");
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("не прошедших сверку — тоже сохранить или забанить (решает владелец); ушёл — из списка сразу", async () => {
    const out = "0x27a3144deeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", near = "0x1a2b3c4deeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    const rowOut = screen.locator(".at-cand", { hasText: "Сверка не пройдена: 0x27a3144d…" });
    const rowNear = screen.locator(".at-cand", { hasText: "Сверка не пройдена: 0x1a2b3c4d…" });
    await rowOut.waitFor();
    assert.ok(await rowOut.getByRole("button", { name: "В сохранённые", exact: true }).isEnabled(), "сверка сделана — сохранить можно");
    await rowOut.getByRole("button", { name: "В сохранённые", exact: true }).click();
    await screen.getByText("Сохранено: 1").waitFor();
    assert.ok(asked.includes(`POST kept/add {"wallet":"${out}"}`), asked.join("\n"));
    assert.equal(await rowOut.count(), 0, "сохранённый — в своём списке, не под «Не прошли сверку»");
    assert.ok(await screen.locator(".at-acc", { hasText: "0x27a3144d…" }).isVisible());
    await rowNear.getByRole("button", { name: "В бан", exact: true }).click();
    assert.ok(!asked.some((u) => u.startsWith("POST kept/ban")), "одно нажатие — не банит");
    await rowNear.getByRole("button", { name: "Точно в бан?", exact: true }).click();
    await screen.getByText("Забанено: 1").waitFor();
    assert.ok(asked.includes(`POST kept/ban {"wallet":"${near}"}`), asked.join("\n"));
    assert.equal(await rowNear.count(), 0, "забаненный — сразу нет, не ждём службу");
    assert.equal(await screen.getByRole("heading", { name: "Не прошли сверку с Hyperliquid" }).count(), 0, "список пуст — и заголовка нет");
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("сохранённые: добавить вручную по адресу или ссылке — без кандидатов; мусор и повтор — без запроса", async () => {
    const w = `0x${"c".repeat(40)}`;
    const { ctx, page, errors, asked } = await open({ owner: true, live: LIVE });
    await page.locator(".drawer-row", { hasText: "Автоторговля" }).click();
    const screen = page.locator(".sheet .screen");
    await screen.getByText("Сохранённых пока нет — бот не входит").waitFor();
    const input = screen.getByRole("textbox", { name: "Адрес трейдера" });
    const add = screen.getByRole("button", { name: "Добавить", exact: true });
    assert.ok(await add.isDisabled(), "пусто — кнопка не нажимается");
    // Поле и кнопка — в строку внутри карточки: поле шире кнопки, кнопка не вылезает за край.
    const [box, btn, card] = await Promise.all([input.boundingBox(), add.boundingBox(),
      screen.locator(".at-add").boundingBox()]);
    assert.ok(box && btn && card, "поле, кнопка и строка видны");
    assert.ok(box.width > btn.width * 1.5, `поле шире кнопки: ${box.width} и ${btn.width}`);
    assert.ok(btn.x + btn.width <= card.x + card.width + 0.5 && box.x >= card.x - 0.5, "внутри строки");
    assert.ok(Math.abs(box.y + box.height / 2 - (btn.y + btn.height / 2)) < 4, "на одной линии");
    await input.fill("не адрес");
    await add.click();
    await page.getByText("Нужен адрес Hyperliquid: 0x и 40 знаков 0–9, a–f (можно ссылкой)").waitFor();
    await input.fill(`https://app.hyperliquid.xyz/explorer/address/0x${"C".repeat(40)}`);
    await input.press("Enter");
    await screen.getByText("Сохранено: 1").waitFor();
    assert.equal(await input.inputValue(), "", "после сохранения поле пустое");
    assert.ok(await screen.locator(".at-acc", { hasText: "0xcccccccc…" }).isVisible());
    await input.fill(w);
    await add.click();
    await page.getByText("Этот трейдер уже в сохранённых").waitFor();
    assert.deepEqual(asked.filter((u) => u.startsWith("POST kept/add")), [`POST kept/add {"wallet":"${w}"}`],
      "ушёл один запрос — адрес в нижнем регистре; мусор и повтор — без запроса");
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
