/*
 * Перекосы фандинга — расчёты и проверка ответа в приложении (src/lib/fund.ts): npm test.
 *
 * Образец досок — tests/fixtures/fund.json: тот же договор проверяет и
 * сервер (tests/test_fund_api.py, ContractTest).
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import {
  FUND_PAGE, FUND_VENUES, PAY_NOW, PAY_OLD, RATE_TINY, boardTotal, cleanQuery, dayAmount, everyHours, leftParts, pageCount, payAmount, rateDigits, validFind, validFundRow,
  validPage, validRows, venueName, type FundRow,
} from "../src/lib/fund.ts";

const FX = JSON.parse(readFileSync(new URL("./fixtures/fund.json", import.meta.url), "utf8")) as {
  now: number; fund: Record<string, FundRow[]>; fundN: Record<string, number>; page: unknown;
};
const ROW: FundRow = { sym: "BTC", ex: "dydx", rate: 0.01, day: 0.24, per: 24, oi: 1e7, vol: 2e7, next: 1_797_706_800 };

test("только децентрализованные биржи: Hyperliquid, dYdX, Lighter (правило владельца 19.12.2026; без Paradex — 20.12.2026)", () => {
  assert.deepEqual(FUND_VENUES.map((v) => v.id), ["hl", "dydx", "lighter"]);
  assert.deepEqual(FUND_VENUES.map((v) => v.name), ["Hyperliquid", "dYdX", "Lighter"]);
  // Значки — свои файлы (официальные с сайтов бирж), не CoinGecko: резкие на ×3 и без чужого сервиса.
  for (const v of FUND_VENUES) {
    assert.match(v.logo, /^\/coins\/venues\/[a-z]+\.(png|svg)$/);
    assert.ok(existsSync(new URL(`../html${v.logo}`, import.meta.url)), v.logo);
  }
  assert.equal(venueName("dydx"), "dYdX");
  for (const gone of ["binance", "bybit", "okx", "orderly", "aster", "deribit", "coinbase", "paradex"]) assert.equal(venueName(gone), "");
});

test("образец досок сервера проходит проверку целиком", () => {
  for (const [ex, rows] of Object.entries(FX.fund)) {
    assert.deepEqual(validRows(rows), rows, ex);
    assert.equal(boardTotal(FX.fundN, ex, rows.length), FX.fundN[ex]);
  }
  const page = validPage(FX.page);
  assert.ok(page);
  assert.equal(page.total, 1);
  assert.equal(page.rows.length, 1);
});

test("сломанная строка — нет строки, а не падение экрана", () => {
  assert.deepEqual(validFundRow(ROW), ROW);
  const bad: unknown[] = [
    null, 5, "x", [], {},
    { ...ROW, sym: "<b>" }, { ...ROW, sym: "btc" }, { ...ROW, sym: "A".repeat(21) }, { ...ROW, sym: "" },
    { ...ROW, ex: "binance" }, { ...ROW, ex: "orderly" }, { ...ROW, ex: "" },
    { ...ROW, rate: 0, day: 0 }, { ...ROW, rate: 5.01, day: 5.01 * 24 }, { ...ROW, rate: Number.NaN }, { ...ROW, rate: "0.01" },
    { ...ROW, day: 9 },                                  // суточная не сходится со ставкой
    // Суточная сходится — отказ только за число выплат.
    { ...ROW, per: 0.5, day: 0.005 }, { ...ROW, per: 25, day: 0.25 }, { ...ROW, per: 0, day: 0 },
    { ...ROW, oi: -1 }, { ...ROW, vol: 1e14 }, { ...ROW, oi: Infinity },
    { ...ROW, next: -1 }, { ...ROW, next: 1.5 }, { ...ROW, next: null },
  ];
  for (const b of bad) assert.equal(validFundRow(b), null, JSON.stringify(b));
  // Лишние поля не проходят на экран.
  assert.deepEqual(validFundRow({ ...ROW, html: "<script>" }), ROW);
  assert.deepEqual(validRows([ROW, null, { ...ROW, ex: "okx" }, ROW]), [ROW, ROW]);
  assert.deepEqual(validRows("x"), []);
  assert.deepEqual(validRows(undefined), []);
});

test("страница доски: сбой сервера — null, сломанные строки — мимо", () => {
  assert.deepEqual(validPage({ ok: true, total: 3, rows: [ROW, { x: 1 }] }), { total: 3, rows: [ROW] });
  for (const b of [null, { ok: false, error: "bad_venue" }, { ok: true }, { ok: true, total: -1 }, { ok: true, total: 1.5 },
    { ok: "true", total: 1, rows: [] }, { total: 1, rows: [] }]) {
    assert.equal(validPage(b), null, JSON.stringify(b));
  }
  assert.deepEqual(validPage({ ok: true, total: 0, rows: "x" }), { total: 0, rows: [] });
});

test("страницы: сколько всего — из счётчика сервера, но не меньше первой страницы", () => {
  assert.equal(boardTotal({ dydx: 45 }, "dydx", 20), 45);
  assert.equal(boardTotal({ dydx: 5 }, "dydx", 20), 20);
  assert.equal(boardTotal({ dydx: "45" }, "dydx", 20), 20);
  assert.equal(boardTotal({ dydx: -3 }, "dydx", 2), 2);
  assert.equal(boardTotal(undefined, "dydx", 7), 7);
  assert.equal(boardTotal({ dydx: 45.7 }, "dydx", 1), 45);
  assert.deepEqual([0, 1, 20, 21, 40, 41].map((n) => pageCount(n)), [1, 1, 1, 2, 2, 3]);
  assert.equal(pageCount(-5), 1);
  assert.equal(FUND_PAGE, 20);
});

test("деньги с позиции: за выплату и в сутки, по модулю ставки", () => {
  assert.equal(payAmount(1000, ROW), 0.1);
  assert.equal(dayAmount(1000, ROW), 2.4);
  const neg = { ...ROW, rate: -0.02, day: -0.06, per: 3 };
  assert.equal(payAmount(500, neg), 0.1);
  assert.ok(Math.abs(dayAmount(500, neg) - 0.3) < 1e-12);
  assert.equal(payAmount(0, ROW), 0);
});

test("как часто платят и сколько до выплаты", () => {
  assert.deepEqual([24, 3, 6, 1, 0].map(everyHours), [1, 8, 4, 24, 24]);
  const T = 1_797_706_800;  // начало часа
  assert.deepEqual(leftParts(T + 3 * 3600 + 5 * 60 + 7, T, 3), { h: 3, m: 5, s: 7 });
  // Часы телефона отстают: до выплаты «дольше шага» — не знаем, отсчёта нет.
  assert.deepEqual(leftParts(T + 3600, T, 24), { h: 1, m: 0, s: 0 });
  assert.equal(leftParts(T + 3601, T, 24), null);
  assert.equal(leftParts(T + 10 * 86_400, T, 24), null);
  assert.deepEqual(leftParts(T + 8 * 3600, T, 3), { h: 8, m: 0, s: 0 });
  assert.deepEqual(leftParts(T + 59, T, 24), { h: 0, m: 0, s: 59 });
  assert.equal(leftParts(0, T, 24), null);                                  // не знаем
  // Наступила: минуту — «сейчас» (нули), потом — до следующей по расписанию.
  assert.deepEqual(leftParts(T, T, 24), { h: 0, m: 0, s: 0 });
  assert.deepEqual(leftParts(T, T + PAY_NOW - 1, 24), { h: 0, m: 0, s: 0 });
  assert.deepEqual(leftParts(T, T + PAY_NOW, 24), { h: 0, m: 59, s: 0 });
  assert.deepEqual(leftParts(T, T + 600, 3), { h: 7, m: 50, s: 0 });       // раз в восемь часов
  assert.deepEqual(leftParts(T, T + 3600 + 30, 24), { h: 0, m: 0, s: 0 });  // следующая тоже наступила
  assert.deepEqual(leftParts(T, T + 2 * 3600 + 61, 24), { h: 0, m: 58, s: 59 });
  // Сутки и больше назад — строка старая, отсчёта нет.
  assert.deepEqual(leftParts(T, T + PAY_OLD - 1, 24), { h: 0, m: 0, s: 1 });
  assert.equal(leftParts(T, T + PAY_OLD, 24), null);
});

test("поиск монеты: запрос — тикер, ответ проверяется (просьба владельца 20.12.2026)", () => {
  assert.equal(cleanQuery("btc"), "BTC");
  assert.equal(cleanQuery(" Eth-usd "), "ETHUSD");
  assert.equal(cleanQuery("бтк <b>"), "B");
  assert.equal(cleanQuery("бтк"), "");
  assert.equal(cleanQuery("x".repeat(40)), "X".repeat(20));
  assert.deepEqual(validFind({ ok: true, q: "BTC", rows: [ROW, { ...ROW, ex: "okx" }, "x"] }), { q: "BTC", rows: [ROW] });
  assert.deepEqual(validFind({ ok: true, q: "DOGE", rows: [] }), { q: "DOGE", rows: [] });
  assert.equal(validFind({ ok: true, q: "DOGE", rows: "x" })?.rows.length, 0);
  for (const bad of [null, "x", { ok: false, error: "bad_q" }, { ok: true, q: "<b>", rows: [] }, { ok: true, q: 5, rows: [] },
    { ok: true, rows: [] }]) assert.equal(validFind(bad), null, JSON.stringify(bad));
  const many = Array.from({ length: 80 }, (_, i) => ({ ...ROW, sym: `C${i}` }));
  assert.equal(validFind({ ok: true, q: "C", rows: many })?.rows.length, 50);
});

test("точность ставки: две значащие цифры — ненулевая ставка не выглядит нулём (ревизия 25.12.2026)", () => {
  // Вживую: 0,0030 % в сутки при двух знаках — «+0,00%», 0,000014 % за выплату — «0,0000%».
  assert.deepEqual([5, 1.08, 0.35, 0.1].map(rateDigits), [2, 2, 2, 2]);
  assert.deepEqual([0.0115, 0.003, 0.00034, 0.000014, 0.0000011].map(rateDigits), [3, 4, 5, 6, 6]);
  assert.deepEqual([-0.003, 0, Number.NaN].map(rateDigits), [4, 2, 2]);
  for (const v of [0.003, -0.0048, 0.000014, 0.00034, 0.0115]) {
    const d = rateDigits(v);
    assert.notEqual(Number(Math.abs(v).toFixed(d)), 0, String(v));  // не ноль
    assert.ok(d <= 6);
  }
  assert.equal(RATE_TINY, 1e-6);
});
