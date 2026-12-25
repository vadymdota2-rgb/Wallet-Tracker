/*
 * Свойства (инварианты) перекосов фандинга на тысячах случайных входов.
 *
 * Как у халвинга и страха и жадности: не «пример → ответ», а правила, которые
 * обязаны выполняться всегда. Генератор детерминированный (зерно SEED) —
 * найденное нарушение воспроизводится, номер случая есть в сообщении.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  FUND_VENUES, PAY_NOW, PAY_OLD, RATE_TINY, boardTotal, cleanQuery, dayAmount, everyHours, leftParts, pageCount, payAmount, rateDigits, validFundRow, validPage, validRows,
} from "../src/lib/fund.ts";

const SEED = 0xf0_4d;
const CASES = 20_000;

/** mulberry32 — маленький детерминированный генератор. */
function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const JUNK: unknown[] = [null, undefined, "", "x", "1", Number.NaN, Infinity, -Infinity, -1, 0, 1e30, true, [], {}, "<b>"];

function pick<T>(r: () => number, xs: readonly T[]): T {
  return xs[Math.floor(r() * xs.length)] as T;
}

/** Строка: чаще годная, иногда с испорченным полем. */
function row(r: () => number): unknown {
  const per = pick(r, [24, 3, 6, 1, 24, 3]);
  const rate = (r() - 0.5) * pick(r, [0.02, 0.2, 2, 10]);
  const base: Record<string, unknown> = {
    sym: pick(r, ["BTC", "ETH", "HYPE", "PEPE", "X1", "<b>", "btc", "", "A".repeat(25)]),
    ex: pick(r, ["hl", "dydx", "paradex", "lighter", "hl", "okx", "binance", ""]),
    rate, day: rate * per, per, oi: r() * 1e9, vol: r() * 1e9,
    next: pick(r, [0, 1_797_706_800, 1_797_706_800 + Math.floor(r() * 86_400)]),
  };
  if (r() < 0.2) base[pick(r, ["sym", "ex", "rate", "day", "per", "oi", "vol", "next"])] = pick(r, JUNK);
  return r() < 0.03 ? pick(r, JUNK) : base;
}

test("проверка строки: прошла — значит годна для экрана", () => {
  const r = rng(SEED);
  let passed = 0;
  for (let i = 0; i < CASES; i++) {
    const x = row(r);
    const ok = validFundRow(x);
    if (!ok) continue;
    passed++;
    const msg = `случай ${i}: ${JSON.stringify(x)}`;
    assert.match(ok.sym, /^[A-Z0-9]{1,20}$/, msg);
    assert.ok(FUND_VENUES.some((v) => v.id === ok.ex), msg);
    for (const k of ["rate", "day", "per", "oi", "vol", "next"] as const) assert.ok(Number.isFinite(ok[k]), msg);
    assert.ok(ok.rate !== 0 && Math.abs(ok.rate) <= 5, msg);
    assert.ok(ok.per >= 1 && ok.per <= 24, msg);
    assert.ok(Math.abs(ok.day - ok.rate * ok.per) <= 1e-6 * Math.max(1, Math.abs(ok.day)), msg);
    assert.ok(ok.oi >= 0 && ok.vol >= 0 && Number.isInteger(ok.next) && ok.next >= 0, msg);
    // Ровно те поля, что в договоре, — ничего чужого на экран.
    assert.deepEqual(Object.keys(ok).sort(), ["day", "ex", "next", "oi", "per", "rate", "sym", "vol"], msg);
    // Проверка идемпотентна.
    assert.deepEqual(validFundRow(ok), ok, msg);
  }
  assert.ok(passed > CASES / 10, `годных случаев мало: ${passed}`);
});

test("доска и страница: никогда не падают, длина не растёт", () => {
  const r = rng(SEED + 1);
  for (let i = 0; i < 2_000; i++) {
    const xs = Array.from({ length: Math.floor(r() * 30) }, () => row(r));
    const rows = validRows(r() < 0.05 ? pick(r, JUNK) : xs);
    assert.ok(rows.length <= xs.length, `случай ${i}`);
    const page = validPage(r() < 0.1 ? pick(r, JUNK) : { ok: true, total: Math.floor(r() * 100), rows: xs });
    if (page) assert.ok(page.rows.length <= xs.length && page.total >= 0, `случай ${i}`);
  }
});

test("страницы и деньги: монотонны и без NaN", () => {
  const r = rng(SEED + 2);
  for (let i = 0; i < CASES; i++) {
    const total = Math.floor(r() * 5000);
    const pages = pageCount(total);
    assert.ok(pages >= 1 && (pages - 1) * 20 < Math.max(total, 1) && pages * 20 >= total, `случай ${i}`);
    const first = Math.floor(r() * 21);
    assert.ok(boardTotal({ hl: r() < 0.2 ? pick(r, JUNK) : total }, "hl", first) >= first, `случай ${i}`);
    const f = validFundRow(row(r));
    if (!f) continue;
    const size = r() * 1e6;
    const pay = payAmount(size, f);
    const day = dayAmount(size, f);
    assert.ok(pay >= 0 && day >= 0 && Number.isFinite(pay) && Number.isFinite(day), `случай ${i}`);
    // В сутки — столько же, сколько выплат в сутки по одной выплате.
    assert.ok(Math.abs(day - pay * f.per) <= 1e-6 * Math.max(1, day), `случай ${i}`);
    assert.ok(everyHours(f.per) >= 1 && everyHours(f.per) <= 24, `случай ${i}`);
  }
});

test("сколько до выплаты: раскладка без потерь, не в минус, не дальше шага, после выплаты — по расписанию", () => {
  const r = rng(SEED + 3);
  for (let i = 0; i < CASES; i++) {
    const now = 1_797_700_000 + Math.floor(r() * 1e6);
    const per = [24, 24, 3, 6, 1, 0.5, 30][Math.floor(r() * 7)]!;
    const next = r() < 0.05 ? 0 : now + Math.floor((r() - 0.4) * 3 * 86_400);
    const left = leftParts(next, now, per);
    const late = now - next;
    const stepOf = everyHours(per) * 3600;
    if (!next || late >= PAY_OLD || next - now > stepOf) { assert.equal(left, null, `случай ${i}`); continue; }
    assert.ok(left, `случай ${i}`);
    assert.ok(left.m < 60 && left.s < 60 && left.h >= 0, `случай ${i}`);
    const sec = left.h * 3600 + left.m * 60 + left.s;
    assert.ok(sec <= stepOf, `случай ${i}`);  // никогда не дольше одного шага биржи
    if (late <= 0) {
      assert.equal(sec, next - now, `случай ${i}`);  // впереди — ровно столько
    } else {
      const step = everyHours(per) * 3600;
      assert.ok(sec <= step, `случай ${i}`);           // не дальше одного шага
      // Следующая выплата — на сетке расписания от прошлой, или «сейчас» у её начала.
      assert.ok(sec === 0 ? late % step < PAY_NOW : (late + sec) % step === 0, `случай ${i}`);
    }
  }
});


test("запрос поиска: всегда тикер (латиница и цифры, до 20), повторная чистка ничего не меняет", () => {
  const r = rng(SEED + 4);
  const chars = "abcXYZ019 -_<>/\\'\"бтк٥ßıİ😀\u0000";
  for (let i = 0; i < CASES; i++) {
    const s = Array.from({ length: Math.floor(r() * 40) }, () => chars[Math.floor(r() * chars.length)]).join("");
    const q = cleanQuery(s);
    assert.match(q, /^[A-Z0-9]{0,20}$/, `случай ${i}: ${JSON.stringify(s)}`);
    assert.equal(cleanQuery(q), q, `случай ${i}`);
  }
});

test("точность ставки: от RATE_TINY до 5 % — не ноль, две значащие цифры, 2–6 знаков", () => {
  const r = rng(SEED + 5);
  for (let i = 0; i < CASES; i++) {
    const v = (r() < 0.5 ? -1 : 1) * 10 ** (Math.log10(RATE_TINY) + r() * (Math.log10(5) - Math.log10(RATE_TINY)));
    const d = rateDigits(v);
    assert.ok(Number.isInteger(d) && d >= 2 && d <= 6, `случай ${i}: ${v} → ${d}`);
    const shown = Number(Math.abs(v).toFixed(d));
    assert.ok(shown > 0, `случай ${i}: ${v} при ${d} знаках — ноль`);
    if (Math.abs(v) < 0.1) assert.ok(Math.abs(shown - Math.abs(v)) / Math.abs(v) <= 0.5, `случай ${i}`);  // не врёт вдвое
  }
});
