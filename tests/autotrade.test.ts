/* Автоторговля — проверка ответа до показа: npm test (node --test). */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { checkAutotrade, shortInst, skipsLine, validAutotrade } from "../src/lib/autotrade.ts";

const SUMMARY = JSON.parse(readFileSync(new URL("./fixtures/autotrade_summary.json", import.meta.url), "utf8")) as Record<string, unknown>;
const LIVE = JSON.parse(readFileSync(new URL("./fixtures/autotrade_live.json", import.meta.url), "utf8")) as Record<string, unknown>;
const GOOD = { ok: true, on: true, backtest: SUMMARY, running: false, started: 1, error: "",
  next: 3, live: LIVE };


test("образцы — годный ответ", () => {
  assert.ok(validAutotrade(GOOD));
  assert.ok(validAutotrade({ ...GOOD, backtest: { ...SUMMARY, variants: [1], by_session: [] } }), "лишние поля не рисуются — не мешают");
  assert.ok(validAutotrade({ ...GOOD, live: { ...LIVE, opens: [] } }), "позиций бота нет — годен");
  assert.ok(validAutotrade({ ...GOOD, backtest: { ...SUMMARY, check: { ...(SUMMARY["check"] as Record<string, unknown>),
    accuracy: { ...((SUMMARY["check"] as Record<string, unknown>)["accuracy"] as Record<string, unknown>), decisions_pct: null, pnl_pct: null } } } }),
    "точности пока не с чем сравнить — null");
  assert.ok(validAutotrade({ ...GOOD, backtest: { ...SUMMARY, check: undefined, calibration: undefined } }),
    "итог без каталога живого бота (без сверки и затрат по нему) — годен");
  for (const old of [{ full: { ...(SUMMARY["full"] as Record<string, unknown>), fees: undefined } }, { venue: undefined },
    { funding: undefined }, { sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), slot_pct: undefined } },
    { trades: [{ ...(SUMMARY["trades"] as Record<string, unknown>[])[0], wallet: undefined }] },
    { leaders: { ...(SUMMARY["leaders"] as Record<string, unknown>), last: [{ wallet: "0xa", trades: 5, wins: 5, pnl: 1 }] } }]) {
    assert.equal(validAutotrade({ ...GOOD, backtest: { ...SUMMARY, ...old } }), false, `итог прежней версии — нет: ${Object.keys(old)}`);
  }
  assert.ok(validAutotrade({ ...GOOD, backtest: null, live: null }));
  assert.ok(validAutotrade({ ...GOOD, running: true, progress: "повтор: 40 %" }));
});

test("любое рисуемое поле не того типа — отказ", () => {
  const stats = LIVE["stats"] as Record<string, unknown>;
  const open = (LIVE["opens"] as Record<string, unknown>[])[0]!;
  const leaders = LIVE["leaders"] as Record<string, unknown>;
  const bl = SUMMARY["leaders"] as Record<string, unknown>;
  const ck = SUMMARY["check"] as Record<string, unknown>;
  const ckRows = ck["rows"] as Record<string, unknown>[];
  const acc = ck["accuracy"] as Record<string, unknown>;
  const cal = SUMMARY["calibration"] as Record<string, unknown>;
  for (const bad of [
    { ...GOOD, ok: "true" }, { ...GOOD, on: 1 }, { ...GOOD, started: Number.NaN },
    { ...GOOD, error: null }, { ...GOOD, live: { ...LIVE, stats: { ...stats, net: "1" } } },
    { ...GOOD, live: { ...LIVE, stats: { ...stats, win_pct: Number.POSITIVE_INFINITY } } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, side: 2 }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, px: "1" }] } },
    { ...GOOD, live: { ...LIVE, opens: undefined } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, lev: "10" }] } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, margin_pct: Number.NaN }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, wallet: 1 }] } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, td: 1 }] } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), max_open: "10" } } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), margin_mode: 1 } } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), fee_maker_pct: "0.02" } } },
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
    { ...GOOD, live: { ...LIVE, skips_24h: [7] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, exit_why: 1 }] } },
    { ...GOOD, live: { ...LIVE, opens: {} } },
    { ...GOOD, live: { ...LIVE, pending: { inst: "SOL", side: 1, px: "1", at: 1 } } },
    { ...GOOD, live: { ...LIVE, pending: { inst: "SOL", side: 3, px: 1, at: 1 } } },
    { ...GOOD, live: { ...LIVE, pending: { inst: "SOL", side: 1, px: 1, until: 1 } } },
    { ...GOOD, live: { ...LIVE, opens: [{ ...open, slot: "1" }] } }, { ...GOOD, live: { ...LIVE, opens: [{ ...open, slot_cap: "1" }] } },
    { ...GOOD, live: { ...LIVE, scan: { at: 1, wallet: "0xa", wallets: 14, ok: "да" } } },
    { ...GOOD, live: { ...LIVE, scan: { at: 1, wallet: 5, wallets: 14, ok: true } } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), slot_pct: "33" } } },
    { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, accuracy: { ...acc, pnl_pct: "18" } } } },
    { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, accuracy: { ...acc, decisions: undefined } } } },
    { ...GOOD, backtest: { ...SUMMARY, calibration: { ...cal, delay_s: "9" } } },
    { ...GOOD, backtest: { ...SUMMARY, calibration: { ...cal, source: { fee_taker: 1 } } } },
    { ...GOOD, backtest: { ...SUMMARY, calibration: { ...cal, samples: null } } },
    { ...GOOD, backtest: { ...SUMMARY, calibration: { ...cal, samples: { slippage: 3 } } } },
    { ...GOOD, backtest: { ...SUMMARY, full: { ...(SUMMARY["full"] as Record<string, unknown>), fees: "1" } } },
    { ...GOOD, backtest: { ...SUMMARY, halves: [1] } }, { ...GOOD, backtest: { ...SUMMARY, halves: [1, "2"] } },
    { ...GOOD, backtest: { ...SUMMARY, halves: { 0: 1, 1: 2 } } }, { ...GOOD, backtest: { ...SUMMARY, halves: undefined } },
    { ...GOOD, backtest: { ...SUMMARY, by_wallet: undefined } }, { ...GOOD, backtest: { ...SUMMARY, by_wallet: [{ key: 1 }] } },
    { ...GOOD, backtest: { ...SUMMARY, leaders: undefined } }, { ...GOOD, backtest: { ...SUMMARY, leaders: { ...bl, days: [[1]] } } },
    { ...GOOD, backtest: { ...SUMMARY, leaders: { ...bl, last: [{ wallet: 1 }] } } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), max_margin_pct: "90" } } },
    { ...GOOD, backtest: { ...SUMMARY, sizing: { ...(SUMMARY["sizing"] as Record<string, unknown>), impact_pct: "0.5" } } },
    { ...GOOD, backtest: { ...SUMMARY, funding: "0.12" } },
    { ...GOOD, backtest: { ...SUMMARY, trades: [{ ...(SUMMARY["trades"] as Record<string, unknown>[])[0], wallet: 5 }] } }, { ...GOOD, backtest: { ...SUMMARY, venue: { name: 1, coins: 1, blocked: 0 } } },
    { ...GOOD, backtest: { ...SUMMARY, venue: { name: "eea", coins: "38", blocked: 0 } } },
    { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, matched: "2" } } }, { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, rows: {} } } },
    { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, rows: [{ ...ckRows[0], live_pct: Number.NaN }] } } },
    { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, rows: [{ ...ckRows[0], model_px_in: "1" }] } } },
    { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, rows: [{ ...ckRows[0], model_why: 1 }] } } },
    { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, rows: [{ ...ckRows[1], side: 0 }] } } },
    { ...GOOD, backtest: { ...SUMMARY, check: { ...ck, rows: [{ ...ckRows[1], live_why: null }] } } },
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

test("короткое имя контракта", () => {
  for (const [inst, want] of [["BTC-USDT-SWAP", "BTC"], ["BTC-USD_UM_XPERP-310404", "BTC"],
    ["H-USD_UM_XPERP-310815", "H"], ["XAU-USDT-SWAP", "XAU"], ["ETH-USDC-SWAP", "ETH-USDC-SWAP"]] as const) {
    assert.equal(shortInst(inst), want);
  }
});

test("пропуски за сутки — по убыванию, по-русски; неизвестный код — как есть", () => {
  assert.equal(skipsLine({ chase: 2, market: 7, new_code: 1 }),
    "ключу OKX закрыт рынок — 7 · цена хуже 0,2 % от его входа — ждали — 2 · new_code — 1");
  assert.equal(skipsLine({}), "");
  assert.equal(skipsLine({ not_leader: 4 }), "не отобранный трейдер — 4");
});
