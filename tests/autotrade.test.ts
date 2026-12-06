/* Автоторговля — проверка ответа до показа: npm test (node --test). */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { avgLeaders, checkAccountDetail, checkAutotrade, checkRun, checkTraderDetail, lapText, liqGap, ruleHint, shortInst, skipsLine, validAutotrade } from "../src/lib/autotrade.ts";

const SUMMARY = JSON.parse(readFileSync(new URL("./fixtures/autotrade_summary.json", import.meta.url), "utf8")) as Record<string, unknown>;
const LIVE = JSON.parse(readFileSync(new URL("./fixtures/autotrade_live.json", import.meta.url), "utf8")) as Record<string, unknown>;
const GOOD = { ok: true, on: true, backtest: SUMMARY, running: false, started: 1, error: "",
  next: 3, live: LIVE };


test("образцы — годный ответ", () => {
  assert.ok(validAutotrade(GOOD));
  assert.ok(validAutotrade({ ...GOOD, backtest: { ...SUMMARY, variants: [1], by_session: [] } }), "лишние поля не рисуются — не мешают");
  assert.ok(validAutotrade({ ...GOOD, live: { ...LIVE, opens: [] } }), "позиций бота нет — годен");
  for (const old of [{ full: { ...(SUMMARY["full"] as Record<string, unknown>), fees: undefined } },
    { venue: { name: "eea", coins: 38, blocked: 1 } }, { sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), fee_maker_pct: 0.02 } },
    { funding: undefined }, { sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), slot_pct: undefined } },
    { trades: [{ ...(SUMMARY["trades"] as Record<string, unknown>[])[0], wallet: undefined }] },
    { leaders: { ...(SUMMARY["leaders"] as Record<string, unknown>), last: [{ wallet: "0xa", trades: 5, wins: 5, pnl: 1 }] } },
    { check: { live: 0 } }, { calibration: { delay_s: 15 } }]) {
    assert.equal(validAutotrade({ ...GOOD, backtest: { ...SUMMARY, ...old } }), false,
      `итог прежней версии (сверка, калибровка, свечи и бумаги OKX, мейкер) — нет: ${Object.keys(old)}`);
  }
  assert.ok(validAutotrade({ ...GOOD, backtest: null, live: null }));
  assert.ok(validAutotrade({ ...GOOD, running: true, progress: "повтор: 40 %" }));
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
  const bl = SUMMARY["leaders"] as Record<string, unknown>;
  for (const bad of [
    { ...GOOD, ok: "true" }, { ...GOOD, on: 1 }, { ...GOOD, started: Number.NaN },
    { ...GOOD, error: null }, { ...GOOD, live: { ...LIVE, stats: { ...stats, net: "1" } } },
    { ...GOOD, live: { ...LIVE, stats: { ...stats, win_pct: Number.POSITIVE_INFINITY } } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, side: 2 }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, px: "1" }] } },
    { ...GOOD, live: { ...LIVE, opens: undefined } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, lev: "10" }] } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, margin_pct: Number.NaN }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, wallet: 1 }] } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, td: 1 }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, liq: "32.5" }] } },
    { ...GOOD, live: { ...LIVE, scan: { ...(LIVE["scan"] as Record<string, unknown>), hot: "2" } } },
    { ...GOOD, live: { ...LIVE, scan: { ...(LIVE["scan"] as Record<string, unknown>), wallet: 5 } } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), fee_taker_pct: "0.05" } } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), margin_mode: 1 } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, count: "2" } } }, { ...GOOD, live: { ...LIVE, leaders: { ...leaders, top: [{}] } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, funnel: { steps: [["все", "840"]], without: [] } } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, funnel: { steps: [[1, 840]], without: [] } } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, funnel: { steps: [["все", 840, 1]], without: [] } } } },
    { ...GOOD, live: { ...LIVE, leaders: { ...leaders, funnel: { steps: [] } } } },
    { ...GOOD, live: { ...LIVE, positions: [{ instId: 1 }] } }, { ...GOOD, live: { ...LIVE, blocked: { "BTC-USDT-SWAP": {} } } }, { ...GOOD, live: { ...LIVE, events: [1] } },
    { ...GOOD, live: { ...LIVE, equity_curve: [[1]] } }, { ...GOOD, live: { ...LIVE, trades: [{}] } },
    { ...GOOD, backtest: { ...SUMMARY, equity: [[1, "x"]] } }, { ...GOOD, backtest: { ...SUMMARY, verdict: "no" } },
    { ...GOOD, backtest: { ...SUMMARY, full: { ...(SUMMARY["full"] as Record<string, unknown>), pf: "1" } } },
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
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), slot_pct: "33" } } },
    { ...GOOD, backtest: { ...SUMMARY, full: { ...(SUMMARY["full"] as Record<string, unknown>), fees: "1" } } },
    { ...GOOD, backtest: { ...SUMMARY, halves: [1] } }, { ...GOOD, backtest: { ...SUMMARY, halves: [1, "2"] } },
    { ...GOOD, backtest: { ...SUMMARY, halves: { 0: 1, 1: 2 } } }, { ...GOOD, backtest: { ...SUMMARY, halves: undefined } },
    { ...GOOD, backtest: { ...SUMMARY, by_wallet: undefined } }, { ...GOOD, backtest: { ...SUMMARY, by_wallet: [{ key: 1 }] } },
    { ...GOOD, backtest: { ...SUMMARY, leaders: undefined } }, { ...GOOD, backtest: { ...SUMMARY, leaders: { ...bl, days: [[1]] } } },
    { ...GOOD, backtest: { ...SUMMARY, leaders: { ...bl, last: [{ wallet: 1 }] } } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), max_margin_pct: "90" } } },
    { ...GOOD, backtest: { ...SUMMARY, funding: "0.12" } },
    { ...GOOD, backtest: { ...SUMMARY, trades: [{ ...(SUMMARY["trades"] as Record<string, unknown>[])[0], wallet: 5 }] } },
    { ...GOOD, progress: 40 },
    { ...GOOD, backtest: { ...SUMMARY, skips: { own_open: "1" } } },
    { ...GOOD, backtest: { ...SUMMARY, last: null } }, { ...GOOD, backtest: { ...SUMMARY, active: [{}] } },
    { ...GOOD, backtest: { ...SUMMARY, trades: [{ ...(SUMMARY["trades"] as Record<string, unknown>[])[0], why: 1 }] } },
    // Итог прежней сетки (мог остаться на сервере) — не по договору.
    { ...GOOD, backtest: { ...SUMMARY, last: undefined, top: [] } },
    null, [], "ok", 1,
  ]) {
    assert.equal(validAutotrade(bad), false, JSON.stringify(bad).slice(0, 120));
  }
});

test("кнопки: отказ с причиной — как есть; испорчен только бэктест — без него; остальное — null", () => {
  const no = { ok: false, error: "no_write" };
  assert.equal(checkAutotrade(no), no);
  assert.equal(checkAutotrade(null), null);
  assert.equal(checkAutotrade({ ok: false } as { ok: boolean }), null);
  const brokenBt = checkAutotrade({ ...GOOD, backtest: { ...SUMMARY, first: "x" } });
  assert.ok(brokenBt && brokenBt.backtest === null && brokenBt.live !== null);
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
});

test("круг опроса: пять трейдеров в минуту (12 с на кошелёк)", () => {
  assert.equal(lapText(14), "3 мин круг", "14 × 12 с = 168 с");
  assert.equal(lapText(5), "1 мин круг");
  assert.equal(lapText(4), "48 с круг");
  assert.equal(lapText(0), "0 с круг");
  assert.equal(lapText(-3), "0 с круг");
});

test("«Пересчитать сейчас»: только известные поля нужных типов; мусор — null", () => {
  assert.deepEqual(checkRun({ ok: true, started: true, running: false, extra: "<script>" }), { ok: true, started: true, running: false });
  assert.deepEqual(checkRun({ ok: false, error: "no_write" }), { ok: false, error: "no_write" });
  assert.deepEqual(checkRun({ ok: true, started: null }), { ok: true }, "null — как нет поля");
  for (const bad of [null, "x", [], {}, { ok: "true" }, { ok: true, started: 1 }, { ok: false, error: 5 }]) {
    assert.equal(checkRun(bad), null, JSON.stringify(bad));
  }
});

test("бэктест: трейдеров в среднем за сутки", () => {
  assert.equal(avgLeaders([[1, 2], [2, 3]]), "2.5");
  assert.equal(avgLeaders([[1, 4], [2, 4]]), "4");
  assert.equal(avgLeaders([]), "0");
  assert.equal(avgLeaders([[1, Number.NaN], [2, 6]]), "6", "мусор — не в счёт");
});

test("короткое имя контракта", () => {
  for (const [inst, want] of [["BTC-USDT-SWAP", "BTC"], ["BTC-USD_UM_XPERP-310404", "BTC"],
    ["H-USD_UM_XPERP-310815", "H"], ["XAU-USDT-SWAP", "XAU"], ["ETH-USDC-SWAP", "ETH-USDC-SWAP"]] as const) {
    assert.equal(shortInst(inst), want);
  }
});

test("пропуски за сутки — по убыванию, по-русски; неизвестный код — как есть", () => {
  assert.equal(skipsLine({ chase: 2, market: 7, new_code: 1 }),
    "ключу OKX закрыт рынок — 7 · цена хуже 0,6 % от его входа — ждали — 2 · new_code — 1");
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
  for (const name of ["5–200 закрытий", "винрейт от 98 %", "позиции не дольше 14 дней", "торгует от 14 дней",
    "полностью закрыл от 3 позиций", "закрывал позиции минимум в 2 разных днях", "без ликвидаций", "плюсов не меньше 2 × минусов",
    "пополнял счёт в убытке не больше 2 раз", "ROI за 30 дней от 10 %"]) {
    assert.match(ruleHint(name), / · $/, name);
  }
  assert.match(ruleHint("полностью закрыл от 3 позиций"), /^не один удачный заход/);
  assert.match(ruleHint("закрывал позиции минимум в 2 разных днях"), /^полные закрытия/);
  assert.equal(ruleHint("новое правило службы"), "");
  assert.equal(ruleHint("доливов в убыток не больше 3 в позиции"), "", "правило снято (06.12.2026)");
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
  assert.deepEqual(checkTraderDetail({ ...good, card: null, now: null, profile: null }), { ...good, card: null, now: null, profile: null });
  assert.deepEqual(checkTraderDetail({ ok: false, error: "not_found" }), { ok: false, error: "not_found" });
  for (const bad of [null, 5, { ok: true }, { ...good, card: { trades: "1" } }, { ...good, now: { at: 1, acct: 2, pos: [["BTC"]] } },
    { ...good, profile: { ...good.profile, spot: [["HYPE", "1", 0, 3]] } }, { ...good, profile: { ...good.profile, orders: [[1]] } },
    { ...good, profile: { ...good.profile, perp: { main: { acct: "x", pos: [] } } } },
    { ...good, profile: { ...good.profile, fills: { n: 1, coins: [["BTC"]] } } }, { ...good, ours: { trades: 0 } },
    { ...good, kept: { wallet: 1 } }, { ...good, kept: { wallet: "0xa", trades: 1, wins: 1, pnl: 1, accounts: 1, since: 1, manual: "да" } },
    { ...good, trades: [1] }]) {
    assert.equal(checkTraderDetail(bad), null, JSON.stringify(bad).slice(0, 80));
  }
});
