/* Автоторговля — проверка ответа до показа: npm test (node --test). */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { ageText, agoText, checkAccountDetail, checkAutotrade, checkTraderDetail, lapText, liqGap, ruleHint, shortInst, skipsLine, validAutotrade } from "../src/lib/autotrade.ts";

const LIVE = JSON.parse(readFileSync(new URL("./fixtures/autotrade_live.json", import.meta.url), "utf8")) as Record<string, unknown>;
const GOOD = { ok: true, on: true, live: LIVE };


test("образец — годный ответ; бэктеста в ответе нет (удалён 06.12.2026)", () => {
  assert.ok(validAutotrade(GOOD));
  assert.ok(validAutotrade({ ...GOOD, live: { ...LIVE, opens: [] } }), "позиций бота нет — годен");
  assert.ok(validAutotrade({ ...GOOD, live: null }));
  assert.ok(validAutotrade({ ...GOOD, bitget: { on: true, live: LIVE } }), "свой счёт Bitget — как свой OKX");
  assert.ok(validAutotrade({ ...GOOD, bitget: { on: false, live: null } }), "Bitget подключали, состояния ещё нет");
});

test("счета друзей: годные — да; id не из 8 hex, поля не того типа — отказ", () => {
  const acc = { id: "0a1b2c3d", name: "Саша", on: false, alive: true, equity: 512.5, opens: 1, trades: 3, net: 12.5,
    error: "", simulated: false };
  assert.ok(validAutotrade({ ...GOOD, accounts: [] }));
  assert.ok(validAutotrade({ ...GOOD, accounts: [acc, { ...acc, id: "ffffffff", equity: null }] }));
  for (const bad of [{ id: "../x" }, { id: "0A1B2C3D" }, { name: 5 }, { on: "yes" }, { alive: 1 }, { equity: "5" },
    { opens: "1" }, { trades: null }, { net: Number.NaN }, { error: null }, { simulated: 0 }]) {
    assert.equal(validAutotrade({ ...GOOD, accounts: [{ ...acc, ...bad }] }), false, JSON.stringify(bad));
  }
  assert.equal(validAutotrade({ ...GOOD, accounts: [1] }), false);
  assert.equal(validAutotrade({ ...GOOD, accounts: {} }), false);
});

test("сохранённые трейдеры: годные — да; поля не того типа — отказ; число вне отбора — число", () => {
  const k = { wallet: `0x${"a".repeat(40)}`, trades: 9, wins: 8, pnl: 42.5, accounts: 2, since: 100 };
  assert.ok(validAutotrade({ ...GOOD, kept: [] }));
  assert.ok(validAutotrade({ ...GOOD, kept: [k] }));
  for (const bad of [{ wallet: 5 }, { trades: "9" }, { wins: null }, { pnl: Number.NaN }, { accounts: "2" }, { since: undefined }]) {
    assert.equal(validAutotrade({ ...GOOD, kept: [{ ...k, ...bad }] }), false, JSON.stringify(bad));
  }
  assert.equal(validAutotrade({ ...GOOD, kept: {} }), false);
  assert.ok(validAutotrade({ ...GOOD, kept: [{ ...k, last: 5 }] }), "последняя сделка — число");
  assert.equal(validAutotrade({ ...GOOD, kept: [{ ...k, last: "вчера" }] }), false);
  assert.ok(validAutotrade({ ...GOOD, kept: [{ ...k, first: 5 }] }), "первая фьючерсная сделка — число");
  assert.equal(validAutotrade({ ...GOOD, kept: [{ ...k, first: "давно" }] }), false);
  const perp = { closes: 10, wr: 90, from: 7, roi: 50, pf: 3, place: 1 };
  assert.ok(validAutotrade({ ...GOOD, kept: [{ ...k, perp }] }), "рейтинг по фьючерсам");
  assert.ok(validAutotrade({ ...GOOD, kept: [{ ...k, perp: { ...perp, roi: null, pf: null } }] }), "ROI нет, профит-фактор ∞");
  assert.ok(validAutotrade({ ...GOOD, kept: [{ ...k, perp: { ...perp, loss: true } }] }), "в чистом убытке");
  for (const bad of [{ ...perp, wr: "90" }, { ...perp, from: undefined }, { ...perp, loss: "да" }, { ...perp, place: undefined }, { ...perp, roi: "x" }, { ...perp, pf: undefined }, 5]) {
    assert.equal(validAutotrade({ ...GOOD, kept: [{ ...k, perp: bad }] }), false, JSON.stringify(bad));
  }
  const card = { entries: 40, dsr: 61.5, fails: ["не скальпер"], unsure: ["торгует от 60 дней"], day: 7, from: 5, capped: true };
  assert.ok(validAutotrade({ ...GOOD, kept: [{ ...k, card }] }), "карточка отбора по Hyperliquid");
  assert.ok(validAutotrade({ ...GOOD, kept: [{ ...k, card: { entries: 0, fails: [], day: 7 } }] }), "прошёл бы, окно всё");
  for (const bad of [{ ...card, fails: "все" }, { ...card, fails: [5] }, { ...card, unsure: [5] }, { ...card, capped: "да" },
    { ...card, dsr: "61" }, { ...card, from: "вчера" }, 5]) {
    assert.equal(validAutotrade({ ...GOOD, kept: [{ ...k, card: bad }] }), false, JSON.stringify(bad));
  }
  const leaders = LIVE["leaders"] as Record<string, unknown>;
  assert.ok(validAutotrade({ ...GOOD, live: { ...LIVE, leaders: { ...leaders, kept: 2 } } }));
  assert.equal(validAutotrade({ ...GOOD, live: { ...LIVE, leaders: { ...leaders, kept: "2" } } }), false);
  assert.ok(validAutotrade({ ...GOOD, live: { ...LIVE, leaders: { ...leaders, banned: 3 } } }));
  assert.equal(validAutotrade({ ...GOOD, live: { ...LIVE, leaders: { ...leaders, banned: "3" } } }), false);
  // Забаненные владельцем кандидаты: кошелёк и когда; мусор — отказ.
  assert.ok(validAutotrade({ ...GOOD, banned: [{ wallet: k.wallet, at: 5 }] }));
  for (const bad of [{}, [{ wallet: 1, at: 5 }], [{ wallet: k.wallet }], ["0xa"]]) {
    assert.equal(validAutotrade({ ...GOOD, banned: bad }), false, JSON.stringify(bad));
  }
});

test("любое рисуемое поле не того типа — отказ", () => {
  const stats = LIVE["stats"] as Record<string, unknown>;
  const open = (LIVE["opens"] as Record<string, unknown>[])[0]!;
  const leaders = LIVE["leaders"] as Record<string, unknown>;
  for (const bad of [
    { ...GOOD, ok: "true" }, { ...GOOD, on: 1 },
    { ...GOOD, live: { ...LIVE, stats: { ...stats, net: "1" } } },
    { ...GOOD, live: { ...LIVE, stats: { ...stats, win_pct: Number.POSITIVE_INFINITY } } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, side: 2 }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, px: "1" }] } },
    { ...GOOD, live: { ...LIVE, opens: undefined } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, lev: "10" }] } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, margin_pct: Number.NaN }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, wallet: 1 }] } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, td: 1 }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, liq: "32.5" }] } },
    { ...GOOD, live: { ...LIVE, scan: { ...(LIVE["scan"] as Record<string, unknown>), hot: "2" } } },
    { ...GOOD, live: { ...LIVE, scan: { ...(LIVE["scan"] as Record<string, unknown>), wallet: 5 } } },
    { ...GOOD, live: { ...LIVE, scan: { ...(LIVE["scan"] as Record<string, unknown>), ws: { on: "да", users: 1, event: 0 } } } },
    { ...GOOD, live: { ...LIVE, scan: { ...(LIVE["scan"] as Record<string, unknown>), ws: { on: true, users: "7", event: 0 } } } },
    { ...GOOD, live: { ...LIVE, scan: { ...(LIVE["scan"] as Record<string, unknown>), ws: { on: true, users: 7 } } } },
    { ...GOOD, live: { ...LIVE, scan: { ...(LIVE["scan"] as Record<string, unknown>), ws: 5 } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, count: "2" } } }, { ...GOOD, live: { ...LIVE, leaders: { ...leaders, top: [{}] } } },
    ...(["entries", "dsr", "edge", "roi", "worst"] as const).map((k) => ({ ...GOOD, live: { ...LIVE, leaders: { ...leaders,
      top: [{ ...(leaders["top"] as Record<string, unknown>[])[0]!, [k]: "1" }] } } })),
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, top: [{ ...(leaders["top"] as Record<string, unknown>[])[0]!, twin: 5 }] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, top: [{ ...(leaders["top"] as Record<string, unknown>[])[0]!, hl: "да" }] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, hl_ok: "1" } } }, { ...GOOD, live: { ...LIVE, leaders: { ...leaders, hl_wait: "1" } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, top: [{ ...(leaders["top"] as Record<string, unknown>[])[0]!, near: 5 }] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, hl_near: "1" } } }, { ...GOOD, live: { ...LIVE, leaders: { ...leaders, near_total: "3" } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, near_wait: "1" } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, hl_out: [{ wallet: 1, fails: [] }] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, hl_out: [{ wallet: "0xa", fails: [5] }] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, hl_out: {} } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, near_out: [{ wallet: "0xa", rule: 5, fails: [] }] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, near_out: [{ wallet: "0xa", rule: "п", fails: [5] }] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, near_out: [{ wallet: 1, rule: "п", fails: [] }] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, near_out: {} } } },
    { ...GOOD, bitget: { on: "да", live: null } }, { ...GOOD, bitget: { on: true, live: { ...LIVE, opens: 5 } } }, { ...GOOD, bitget: 5 },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, funnel: { steps: [["все", "840"]], without: [] } } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, funnel: { steps: [[1, 840]], without: [] } } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, funnel: { steps: [["все", 840, 1]], without: [] } } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, funnel: { steps: [] } } } },
    { ...GOOD, live: { ...LIVE, positions: [{ instId: 1 }] } }, { ...GOOD, live: { ...LIVE, blocked: { "BTC-USDT-SWAP": {} } } }, { ...GOOD, live: { ...LIVE, events: [1] } },
    { ...GOOD, live: { ...LIVE, equity_curve: [[1]] } }, { ...GOOD, live: { ...LIVE, trades: [{}] } },
    { ...GOOD, live: { ...LIVE, stats: { ...stats, pf: "0.8" } } },
    { ...GOOD, live: { ...LIVE, key_problem: 50124 } }, { ...GOOD, live: { ...LIVE, skips_24h: { market: "7" } } },
    { ...GOOD, live: { ...LIVE, skips_24h: [7] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, exit_why: 1 }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, exit_maker: "да" }] } },
    { ...GOOD, live: { ...LIVE, opens: {} } },
    { ...GOOD, live: { ...LIVE, pending: { inst: "SOL", side: 1, px: "1", at: 1 } } },
    { ...GOOD, live: { ...LIVE, pending: { inst: "SOL", side: 3, px: 1, at: 1 } } },
    { ...GOOD, live: { ...LIVE, pending: { inst: "SOL", side: 1, px: 1, until: 1 } } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, slot: "1" }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, slot_cap: "1" }] } },
    { ...GOOD, live: { ...LIVE, scan: { at: 1, wallet: "0xa", wallets: 14, ok: "да" } } },
    { ...GOOD, live: { ...LIVE, scan: { at: 1, wallet: 5, wallets: 14, ok: true } } },
    null, [], "ok", 1,
  ]) {
    assert.equal(validAutotrade(bad), false, JSON.stringify(bad).slice(0, 120));
  }
});

test("кнопки: отказ с причиной — как есть; годный — как есть; остальное — null", () => {
  const no = { ok: false, error: "no_write" };
  assert.equal(checkAutotrade(no), no);
  assert.equal(checkAutotrade(null), null);
  assert.equal(checkAutotrade({ ok: false } as { ok: boolean }), null);
  assert.equal(checkAutotrade({ ...GOOD, live: { ...LIVE, alive: "yes" } }), null);
  assert.equal(checkAutotrade(GOOD), GOOD);
});

test("запас до ликвидации: от нынешней цены (нет — от входа), по стороне; нет оценки OKX — null", () => {
  assert.equal(liqGap({ side: 1, px: 90, mark: 100, liq: 80 }), 20, "лонг: цена падает к ликвидации");
  assert.equal(liqGap({ side: -1, px: 90, mark: 100, liq: 125 }), 25, "шорт: цена растёт к ликвидации");
  assert.equal(liqGap({ side: 1, px: 50, liq: 40 }), 20, "нет нынешней — от цены входа");
  assert.equal(liqGap({ side: 1, px: 50, mark: 0, liq: 40 }), 20);
  assert.equal(liqGap({ side: 1, px: 100, mark: 70, liq: 80 }), 0, "уже за ценой ликвидации — 0, не минус");
  for (const op of [{ side: 1, px: 100, mark: 100 }, { side: 1, px: 100, liq: 0 }, { side: 1, px: 0, liq: 5 },
    { side: 1, px: 100, liq: Number.NaN }]) {
    assert.equal(liqGap(op), null, JSON.stringify(op));
  }
  const open = (LIVE["opens"] as { side: number; px: number; mark: number; liq: number }[])[0]!;
  assert.ok(Math.abs(liqGap(open)! - 19.554) < 0.01, "образец: лонг 40,4 → ликвидация 32,5");
});

test("опрос: все отобранные с копиями — круга нет (кошелёк пустой) — годный ответ", () => {
  assert.ok(validAutotrade({ ...GOOD, live: { ...LIVE, scan: { at: 1, wallet: "", wallets: 0, hot: 3, ok: true } } }));
  assert.ok(validAutotrade({ ...GOOD, live: { ...LIVE, scan: { at: 1, wallet: "", wallets: 0, hot: 3, ok: true,
                                                                ws: { on: false, users: 0, event: 0 } } } }), "WebSocket — по договору");
});

test("круг опроса: пять трейдеров в минуту (12 с на кошелёк)", () => {
  assert.equal(lapText(14), "3 мин круг", "14 × 12 с = 168 с");
  assert.equal(lapText(5), "1 мин круг");
  assert.equal(lapText(4), "48 с круг");
  assert.equal(lapText(0), "0 с круг");
  assert.equal(lapText(-3), "0 с круг");
});

test("последняя сделка — сколько прошло: «2 дня назад», «1 д 2 ч назад»", () => {
  const now = 10 * 86_400_000, M = 60_000, H = 60 * M, D = 24 * H;
  for (const [ago, want] of [[0, "только что"], [-5 * M, "только что"], [59_999, "только что"], [M, "1 мин назад"],
    [59 * M, "59 мин назад"], [H, "1 ч назад"], [23 * H + 59 * M, "23 ч назад"], [D, "1 день назад"],
    [2 * D, "2 дня назад"], [5 * D, "5 дней назад"], [D + 2 * H, "1 д 2 ч назад"], [D + 2 * H + 30 * M, "1 д 2 ч назад"],
    [21 * D, "21 день назад"], [22 * D, "22 дня назад"], [11 * D, "11 дней назад"], [12 * D, "12 дней назад"],
    [14 * D, "14 дней назад"], [111 * D, "111 дней назад"]] as const) {
    assert.equal(agoText(now - ago, now), want, String(ago));
  }
});

test("сколько дней счёту от первой фьючерсной сделки: «счёту 412 дней»", () => {
  const D = 86_400_000, now = 1000 * D;
  for (const [ago, want] of [[0, "счёту меньше дня"], [-D, "счёту меньше дня"], [D - 1, "счёту меньше дня"], [D, "счёту 1 день"],
    [2 * D + 5, "счёту 2 дня"], [11 * D, "счёту 11 дней"], [412 * D, "счёту 412 дней"], [421 * D, "счёту 421 день"]] as const) {
    assert.equal(ageText(now - ago, now), want, String(ago));
  }
});

test("короткое имя контракта", () => {
  for (const [inst, want] of [["BTC-USDT-SWAP", "BTC"], ["BTC-USD_UM_XPERP-310404", "BTC"],
    ["H-USD_UM_XPERP-310815", "H"], ["XAU-USDT-SWAP", "XAU"], ["ETH-USDC-SWAP", "ETH-USDC-SWAP"]] as const) {
    assert.equal(shortInst(inst), want);
  }
});

test("пропуски за сутки — по убыванию, по-русски; неизвестный код — как есть", () => {
  assert.equal(skipsLine({ chase: 2, market: 7, new_code: 1 }),
    "ключу OKX закрыт рынок — 7 · цена хуже 0,7 % от его входа — ждали — 2 · new_code — 1");
  assert.equal(skipsLine({}), "");
  assert.equal(skipsLine({ whale_out: 4 }), "трейдер уже закрыл позицию — 4");
  assert.equal(skipsLine({ illiquid: 3 }), "неликвидная монета: оборот OKX за сутки меньше 3 млн $ — 3");
  assert.equal(skipsLine({ net: 2 }), "OKX не ответил (сеть или перегрузка) — сигнал ждал повтора — 2");
});

test("разворот друга: годный — как есть; отказ — с причиной; мусор — null", () => {
  const d = { ok: true, id: "0a1b2c3d", stats: LIVE["stats"], equity_curve: [[1, 2]], trades: LIVE["trades"],
    opens: LIVE["opens"], events: ["вход"] };
  assert.equal(checkAccountDetail(d), d);
  assert.deepEqual(checkAccountDetail({ ok: false, error: "not_found" }), { ok: false, error: "not_found" });
  for (const bad of [null, "x", { ...d, id: 5 }, { ...d, stats: { ...(d.stats as Record<string, unknown>), net: "1" } },
    { ...d, trades: [{ ...(d.trades as Record<string, unknown>[])[0], wallet: 5 }] }, { ...d, opens: [{}] },
    { ...d, events: [1] }, { ...d, equity_curve: [[1]] }, { ok: false }]) {
    assert.equal(checkAccountDetail(bad), null, JSON.stringify(bad));
  }
});

test("ruleHint: у каждого правила воронки — пояснение, неизвестное — без него", () => {
  const funnel = (LIVE["leaders"] as { funnel: { steps: [string, number][]; without: [string, number][] } }).funnel;
  for (const [name] of [...funnel.steps.slice(1), ...funnel.without]) {
    assert.match(ruleHint(name), / · $/, name);
  }
  // Все правила службы (WhaleScanner core.trader_rules) — по порядку.
  for (const name of ["от 25 закрытых позиций за 180 дней", "торгует от 60 дней", "торговал за последние 14 дней",
    "не скальпер: позиций короче 20 минут — меньше 50 %", "запас на опоздание: ход в его пользу от 0.3 % за позицию",
    "без ликвидаций", "убыток позиции не больше 25 % капитала",
    "не усредняет убытки: доливал в минус реже чем в каждой третьей позиции", "пополнял счёт в убытке не больше 2 раз",
    "оборот не больше 50 капиталов в сутки", "профит-фактор от 1.5", "умение доказано: дефлированный Шарп от 50 %"]) {
    assert.match(ruleHint(name), / · $/, name);
  }
  assert.match(ruleHint("запас на опоздание: ход в его пользу от 0.3 % за позицию"), /^средний ход цены/);
  assert.match(ruleHint("умение доказано: дефлированный Шарп от 50 %"), /^вероятность, что его дневной доход/);
  assert.equal(ruleHint("новое правило службы"), "");
  for (const gone of ["винрейт от 95 %", "5–200 закрытий", "ROI за 30 дней от 10 %", "закрывал позиции минимум в 2 разных днях"]) {
    assert.equal(ruleHint(gone), "", `правило снято (11.12.2026): ${gone}`);
  }
  assert.equal(ruleHint("все кошельки с закрытиями"), "");
});

test("checkTraderDetail: годный — как есть, отказ — с причиной, мусор — null", () => {
  const good = {
    ok: true, wallet: "0xa", card: { trades: 1, roi: 2 }, now: { at: 1, acct: 2, pos: [["BTC", 1, 2, 3, 4, false, 5, 6, 7]] },
    profile: { at: 1, perp: { main: { acct: 1, pos: [["BTC", 1, 2, 3, 4, 5, 6, true, 7, 8, 9]] } }, spot: [["HYPE", 1, 0, 3]],
               portfolio: { day: { pnl: 1 } }, fills: { n: 1, coins: [["BTC", 1, 2]] }, orders: [["BTC", "sell", 1, 2, 3, "Stop", true]],
               stake: { delegated: 1 } },
    kept: null, ours: { trades: 0, wins: 0, net: 0 }, trades: [],
  };
  assert.deepEqual(checkTraderDetail(good), good);
  assert.ok(checkTraderDetail({ ...good, profile: { ...good.profile, first: 5 } }), "первая фьючерсная сделка — число");
  assert.deepEqual(checkTraderDetail({ ...good, card: null, now: null, profile: null }), { ...good, card: null, now: null, profile: null });
  assert.ok(checkTraderDetail({ ...good, card: { trades: 1, fails: ["правило"], day: 7, capped: true } }), "карточка сохранённого");
  assert.deepEqual(checkTraderDetail({ ok: false, error: "not_found" }), { ok: false, error: "not_found" });
  for (const bad of [null, 5, { ok: true }, { ...good, card: { trades: "1" } }, { ...good, now: { at: 1, acct: 2, pos: [["BTC"]] } },
    { ...good, profile: { ...good.profile, spot: [["HYPE", "1", 0, 3]] } }, { ...good, profile: { ...good.profile, orders: [[1]] } },
    { ...good, profile: { ...good.profile, perp: { main: { acct: "x", pos: [] } } } },
    { ...good, profile: { ...good.profile, fills: { n: 1, coins: [["BTC"]] } } }, { ...good, ours: { trades: 0 } },
    { ...good, profile: { ...good.profile, first: "давно" } },
    { ...good, kept: { wallet: 1 } }, { ...good, kept: { wallet: "0xa", trades: 1, wins: 1, pnl: 1, accounts: 1, since: 1, last: "вчера" } },
    { ...good, card: { trades: 1, fails: [1] } }, { ...good, card: { trades: 1, capped: 1 } }, { ...good, card: { day: "вчера" } },
    { ...good, trades: [1] }]) {
    assert.equal(checkTraderDetail(bad), null, JSON.stringify(bad).slice(0, 80));
  }
});
