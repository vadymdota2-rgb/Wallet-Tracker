/*
 * Календарь — проверка ответа и расчёты экрана (src/lib/calendar.ts): npm test.
 *
 * Образец ответа — tests/fixtures/calendar.json: его собирает сам сервер
 * (wt_calendar) из выдуманных источников (tests/calendar_fake.py), и тест
 * test_calendar_api.FixtureTest следит, что образец не отстал от сервера.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  COUNTRIES, ITEMS_MAX, MACRO_KEY, SRC_NAME, TOPIC, allDay, ccOf, countriesIn, countdownParts, dayKey, explainKey, groupDays, inKind, isPast, macroKey,
  pickHero, validCal, validEv,
} from "../src/lib/calendar.ts";
import type { CalEv } from "../src/lib/types.ts";

const REAL = JSON.parse(readFileSync(new URL("./fixtures/calendar.json", import.meta.url), "utf8")) as {
  ok: true; at: number; items: CalEv[]; now: number;
};
const NOW = REAL.now;
const T = 1_799_582_400;
const DAY = 86_400;

test("образец сервера принимается целиком", () => {
  const r = validCal(REAL);
  assert.ok(r);
  assert.equal(r.items.length, REAL.items.length);
  assert.deepEqual(r.items.map((e) => e.t), REAL.items.map((e) => e.t));
  assert.equal(r.at, REAL.at);
  // Лишнее поле ответа (now — только для тестов) в результат не попадает.
  assert.equal("now" in r, false);
});

test("ответ не того вида — null", () => {
  for (const bad of [null, 5, "x", [], {}, { ok: false, at: T, items: [] }, { ok: true, at: "1", items: [] },
    { ok: true, at: T, items: "x" }, { ok: true, at: 5, items: [] }, { ok: true, at: T + 1e10, items: [] }]) {
    assert.equal(validCal(bad), null, JSON.stringify(bad));
  }
  assert.deepEqual(validCal({ ok: true, at: T, items: [] }), { ok: true, at: T, items: [] });
});

test("плохое событие выпадает, остальная лента остаётся, по времени", () => {
  const good = { k: "fomc", t: T + 100, imp: "high" };
  const r = validCal({ ok: true, at: T, items: [good, { k: "x", t: T, imp: "high" }, 5, null, { ...good, t: T + 50 }] });
  assert.deepEqual(r?.items.map((e) => e.t), [T + 50, T + 100]);
  const many = Array.from({ length: ITEMS_MAX + 50 }, (_, i) => ({ ...good, t: T + i }));
  assert.equal(validCal({ ok: true, at: T, items: many })?.items.length, ITEMS_MAX);
});

test("событие макро: код, страна, источник; лишнее — мимо", () => {
  const base = { k: "macro", t: T, imp: "high", m: "cpi", cc: "USD", src: "BLS", title: "Consumer Price Index" };
  assert.deepEqual(validEv(base), base);
  assert.deepEqual(validEv({ ...base, tent: true, day: true, extra: "<b>" }), { ...base, day: true });
  assert.deepEqual(validEv({ ...base, day: "yes", title: "a\u0000b" }), { k: "macro", t: T, imp: "high", m: "cpi", cc: "USD", src: "BLS" });
  for (const [cc, src] of [["JPY", "BOJ"], ["CAD", "BOC"], ["AUD", "RBA"], ["CHF", "SNB"], ["EUR", "ECB"]]) {
    assert.deepEqual(validEv({ ...base, m: "rate", cc, src }), { ...base, m: "rate", cc, src });
  }
  // Банк Англии убран 29.12.2026 (нет разрешения): ни его, ни фунта.
  for (const bad of [{ ...base, m: "eps" }, { ...base, cc: "RUB" }, { ...base, src: "FF" }, { ...base, imp: "top" },
    { ...base, src: "BOE" }, { ...base, cc: "GBP" }, { ...base, m: "constructor" }, { ...base, src: "toString" },
    { ...base, t: 1.5 }, { ...base, t: "1799582400" }, { ...base, src: 5 }, { ...base, m: 5 }, { ...base, t: 5 },
    { ...base, t: 3_000_000_000 }]) {
    assert.equal(validEv(bad), null, JSON.stringify(bad));
  }
});

test("решения ФРС; экспираций, листингов, опционов, разлоков и отчётов нет", () => {
  assert.deepEqual(validEv({ k: "fomc", t: T, imp: "high", tent: true }), { k: "fomc", t: T, imp: "high" });
  // Убраны 29.12.2026 — только макро, и только с разрешением; старый ответ с ними не проходит.
  for (const bad of [{ k: "cme", t: T, imp: "mid" }, { k: "list", t: T, imp: "mid", ex: "OKX", title: "OKX will list ABC", de: false },
    { k: "opt", t: T, imp: "mid", sym: "BTC", n: 7.5e8, mp: 98000, pcr: 0.67 },
    { k: "unl", t: T, imp: "high", sym: "ARB", usd: 6e7, pct: 1.2 }, { k: "earn", t: T, imp: "high", sym: "COIN" }]) {
    assert.equal(validEv(bad), null, JSON.stringify(bad));
  }
});

test("название макро: по коду, у старых выпусков — по тексту (ADP раньше NFP)", () => {
  for (const [code, key] of Object.entries(MACRO_KEY)) assert.equal(macroKey({ m: code }), key);
  assert.equal(macroKey({ m: "zzz", title: "ADP Non-Farm Employment Change" }), "cal_m_adp");
  assert.equal(macroKey({ title: "Non-Farm Employment Change" }), "cal_m_nfp");
  assert.equal(macroKey({ title: "Core CPI m/m" }), "cal_m_core_cpi");
  assert.equal(macroKey({ title: "CPI y/y" }), "cal_m_cpi");
  assert.equal(macroKey({ title: "Something Else" }), null);
  assert.equal(macroKey({}), null);
  // Унаследованное имя объекта — не код события.
  assert.equal(macroKey({ m: "constructor" }), null);
  // Каждое наше название объяснено своей темой.
  for (const key of Object.values(MACRO_KEY)) assert.ok(TOPIC[key], key);
});

test("объяснение: по виду, у макро — по названию", () => {
  assert.equal(explainKey({ k: "macro", t: T, imp: "high", m: "cpi" }), "cal_x_cpi");
  assert.equal(explainKey({ k: "macro", t: T, imp: "high", m: "rate" }), "cal_x_rate");
  assert.equal(explainKey({ k: "macro", t: T, imp: "mid", title: "Unknown" }), "cal_x_other");
  assert.equal(explainKey({ k: "fomc", t: T, imp: "high" }), "cal_x_fomc");
  assert.equal(explainKey({ k: "cme", t: T, imp: "mid" }), "cal_x_other");
  assert.equal(explainKey({ k: "list", t: T, imp: "mid" }), "cal_x_other");
  assert.deepEqual(Object.keys(SRC_NAME).sort(), ["BEA", "BLS", "BOC", "BOJ", "CENSUS", "DOL", "ECB", "FED", "RBA", "SNB"]);
});

test("событие дня, прошедшее, фильтр", () => {
  const unl: CalEv = { k: "unl", t: T, imp: "high" };
  const boj: CalEv = { k: "macro", t: T, imp: "high", day: true };
  const cpi: CalEv = { k: "macro", t: T, imp: "high" };
  const earn: CalEv = { k: "earn", t: T, imp: "mid", when: "day" };
  const pre: CalEv = { ...earn, when: "pre" };
  assert.deepEqual([unl, boj, cpi, earn, pre].map((e) => allDay(e)), [true, true, false, true, false]);
  // Событие часа прошло через час, событие дня — через сутки.
  assert.equal(isPast(cpi, T + 3600), false);
  assert.equal(isPast(cpi, T + 3601), true);
  assert.equal(isPast(boj, T + 3601), false);
  assert.equal(isPast(boj, T + DAY + 1), true);
  const fomc: CalEv = { k: "fomc", t: T, imp: "high" };
  const usd: CalEv = { ...cpi, cc: "USD" };
  const jpy: CalEv = { ...boj, cc: "JPY" };
  const chf: CalEv = { k: "macro", t: T, imp: "mid", cc: "CHF" };
  const all = [usd, fomc, jpy, chf];
  // Фильтр по стране: решение ФРС — США.
  assert.deepEqual(all.filter((e) => inKind(e, "USD")), [usd, fomc]);
  assert.deepEqual(all.filter((e) => inKind(e, "JPY")), [jpy]);
  assert.deepEqual(all.filter((e) => inKind(e, "CHF")), [chf]);
  assert.deepEqual(all.filter((e) => inKind(e, "CAD")), []);
  assert.equal(all.filter((e) => inKind(e, "all")).length, all.length);
  assert.equal(ccOf(fomc), "USD");
  assert.equal(ccOf({ k: "macro" }), undefined);
  // В фильтре — только страны ленты, в постоянном порядке.
  assert.deepEqual(countriesIn([chf, fomc, jpy]), ["USD", "JPY", "CHF"]);
  assert.deepEqual(countriesIn([]), []);
  assert.deepEqual([...COUNTRIES], ["USD", "EUR", "JPY", "CAD", "AUD", "CHF"]);
});

test("ближайшее важное — назначенное на час", () => {
  const boj: CalEv = { k: "macro", t: T + 20, imp: "high", day: true };
  const claims: CalEv = { k: "macro", t: T + 30, imp: "mid" };
  const cpi: CalEv = { k: "macro", t: T + 40, imp: "high" };
  assert.equal(pickHero([boj, claims, cpi], T), cpi);
  assert.equal(pickHero([boj, claims], T), boj);
  assert.equal(pickHero([claims], T), claims);
  assert.equal(pickHero([{ ...cpi, t: T - 5 }], T), null);
  // Наступившее ровно сейчас — уже не «ближайшее»: отсчитывать нечего.
  assert.equal(pickHero([{ ...cpi, t: T }], T), null);
  assert.equal(pickHero([], T), null);
});

test("лента по местным дням, отсчёт по частям", () => {
  const a: CalEv = { k: "fomc", t: T, imp: "high" };
  const b: CalEv = { k: "macro", t: T + 60, imp: "mid" };
  const c: CalEv = { k: "macro", t: T + 2 * DAY, imp: "mid" };
  const g = groupDays([a, b, c]);
  assert.equal(g.length, 2);
  assert.deepEqual(g[0], [dayKey(T), [a, b]]);
  assert.deepEqual(g[1], [dayKey(T + 2 * DAY), [c]]);
  assert.deepEqual(groupDays([]), []);
  assert.deepEqual(countdownParts(2 * DAY + 4 * 3600 + 5 * 60 + 7), { d: 2, h: 4, m: 5, s: 7 });
  assert.deepEqual(countdownParts(-5), { d: 0, h: 0, m: 0, s: 0 });
  assert.deepEqual(countdownParts(59.9), { d: 0, h: 0, m: 0, s: 59 });
  assert.equal(dayKey(T) <= T, true);
  assert.equal(T - dayKey(T) < DAY, true);
});

test("в образце — всё, что обещано: макро ведомств и решения центробанков — и только это", () => {
  const r = validCal(REAL)!;
  assert.deepEqual([...new Set(r.items.map((e) => e.k))].sort(), ["fomc", "macro"]);
  const srcs = new Set(r.items.filter((e) => e.k === "macro").map((e) => e.src));
  assert.deepEqual([...srcs].sort(), ["BEA", "BLS", "BOC", "BOJ", "CENSUS", "DOL", "ECB", "FED", "RBA", "SNB"]);
  assert.deepEqual(countriesIn(r.items), [...COUNTRIES]);
  assert.ok(r.items.every((e) => e.t >= NOW - 8 * DAY && e.t <= NOW + 46 * DAY));
  assert.ok(pickHero(r.items.filter((e) => !isPast(e, NOW)), NOW));
});
