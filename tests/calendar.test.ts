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
  ITEMS_MAX, MACRO_KEY, SRC_NAME, TOPIC, allDay, countdownParts, dayKey, explainKey, groupDays, inKind, isPast, linkOk,
  macroKey, pickHero, validCal, validEv,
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
  assert.deepEqual(validEv({ ...base, tent: true, day: true, extra: "<b>" }), { ...base, tent: true, day: true });
  assert.deepEqual(validEv({ ...base, tent: 1, day: "yes", title: "a\u0000b" }), { k: "macro", t: T, imp: "high", m: "cpi", cc: "USD", src: "BLS" });
  for (const bad of [{ ...base, m: "eps" }, { ...base, cc: "RUB" }, { ...base, src: "FF" }, { ...base, imp: "top" },
    { ...base, t: 1.5 }, { ...base, t: "1799582400" }, { ...base, src: 5 }, { ...base, m: 5 }, { ...base, t: 5 },
    { ...base, t: 3_000_000_000 }]) {
    assert.equal(validEv(bad), null, JSON.stringify(bad));
  }
});

test("листинг: биржа, заголовок, ссылка только на биржу", () => {
  const base = { k: "list", t: T, imp: "mid", ex: "OKX", title: "OKX will list ABC", de: false };
  assert.deepEqual(validEv(base), base);
  assert.deepEqual(validEv({ ...base, url: "https://www.okx.com/x" }), { ...base, url: "https://www.okx.com/x" });
  for (const bad of [{ ...base, url: "https://evil.com/" }, { ...base, url: "javascript:alert(1)" }, { ...base, ex: "Binance" },
    { ...base, title: "" }, { ...base, title: "x".repeat(141) }, { ...base, de: "no" }, { ...base, title: "a\nb" }]) {
    assert.equal(validEv(bad), null, JSON.stringify(bad));
  }
  assert.equal(linkOk("https://announcements.bybit.com/en/a"), true);
  for (const bad of ["http://www.okx.com/", "https://u:p@www.okx.com/", "https://www.okx.com:8443/", "not a url", 5, "x".repeat(401)]) {
    assert.equal(linkOk(bad), false, String(bad));
  }
});

test("экспирации, разлоки, CME и решения ФРС", () => {
  const opt = { k: "opt", t: T, imp: "mid", sym: "BTC", n: 7.5e8, mp: 98000, pcr: 0.67, px: 50000 };
  assert.deepEqual(validEv(opt), opt);
  assert.deepEqual(validEv({ ...opt, pcr: null, px: -1 }), { k: "opt", t: T, imp: "mid", sym: "BTC", n: 7.5e8, mp: 98000, pcr: null });
  for (const bad of [{ ...opt, sym: "DOGE" }, { ...opt, n: Infinity }, { ...opt, n: -1 }, { ...opt, n: 2e13 }, { ...opt, mp: -1 },
    { ...opt, pcr: "1" }]) {
    assert.equal(validEv(bad), null, JSON.stringify(bad));
  }
  const unl = { k: "unl", t: T, imp: "high", sym: "ARB", usd: 6e7, pct: 1.2, name: "Arbitrum" };
  assert.deepEqual(validEv(unl), unl);
  assert.deepEqual(validEv({ ...unl, pct: undefined, name: 5 }), { k: "unl", t: T, imp: "high", sym: "ARB", usd: 6e7, pct: null });
  for (const bad of [{ ...unl, sym: "a b" }, { ...unl, usd: NaN }, { ...unl, pct: 500 }]) assert.equal(validEv(bad), null);
  assert.deepEqual(validEv({ k: "cme", t: T, imp: "mid", x: 1 }), { k: "cme", t: T, imp: "mid" });
  assert.deepEqual(validEv({ k: "fomc", t: T, imp: "high", tent: true }), { k: "fomc", t: T, imp: "high", tent: true });
  // Отчётов компаний в календаре больше нет — такое событие не принимается.
  assert.equal(validEv({ k: "earn", t: T, imp: "high", sym: "COIN" }), null);
});

test("название макро: по коду, у старых выпусков — по тексту (ADP раньше NFP)", () => {
  for (const [code, key] of Object.entries(MACRO_KEY)) assert.equal(macroKey({ m: code }), key);
  assert.equal(macroKey({ m: "zzz", title: "ADP Non-Farm Employment Change" }), "cal_m_adp");
  assert.equal(macroKey({ title: "Non-Farm Employment Change" }), "cal_m_nfp");
  assert.equal(macroKey({ title: "Core CPI m/m" }), "cal_m_core_cpi");
  assert.equal(macroKey({ title: "CPI y/y" }), "cal_m_cpi");
  assert.equal(macroKey({ title: "Something Else" }), null);
  assert.equal(macroKey({}), null);
  // Каждое наше название объяснено своей темой.
  for (const key of Object.values(MACRO_KEY)) assert.ok(TOPIC[key], key);
});

test("объяснение: по виду, у макро — по названию", () => {
  assert.equal(explainKey({ k: "macro", t: T, imp: "high", m: "cpi" }), "cal_x_cpi");
  assert.equal(explainKey({ k: "macro", t: T, imp: "high", m: "rate" }), "cal_x_rate");
  assert.equal(explainKey({ k: "macro", t: T, imp: "mid", title: "Unknown" }), "cal_x_other");
  assert.equal(explainKey({ k: "fomc", t: T, imp: "high" }), "cal_x_fomc");
  assert.equal(explainKey({ k: "list", t: T, imp: "mid" }), "cal_x_list");
  assert.equal(explainKey({ k: "earn", t: T, imp: "mid" }), "cal_x_other");
  assert.deepEqual(Object.keys(SRC_NAME).sort(), ["BEA", "BLS", "BOE", "BOJ", "CENSUS", "DOL", "ECB", "FED"]);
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
  const cme: CalEv = { k: "cme", t: T, imp: "mid" };
  const list: CalEv = { k: "list", t: T, imp: "mid" };
  const opt: CalEv = { k: "opt", t: T, imp: "mid" };
  const all = [cpi, fomc, cme, list, opt, unl];
  assert.deepEqual(all.filter((e) => inKind(e, "macro")), [cpi, fomc]);
  assert.deepEqual(all.filter((e) => inKind(e, "opt")), [cme, opt]);
  assert.deepEqual(all.filter((e) => inKind(e, "list")), [list]);
  assert.deepEqual(all.filter((e) => inKind(e, "unl")), [unl]);
  assert.equal(all.filter((e) => inKind(e, "all")).length, all.length);
});

test("ближайшее важное — назначенное на час и не листинг", () => {
  const list: CalEv = { k: "list", t: T + 10, imp: "high" };
  const boj: CalEv = { k: "macro", t: T + 20, imp: "high", day: true };
  const claims: CalEv = { k: "macro", t: T + 30, imp: "mid" };
  const cpi: CalEv = { k: "macro", t: T + 40, imp: "high" };
  assert.equal(pickHero([list, boj, claims, cpi], T), cpi);
  assert.equal(pickHero([list, boj, claims], T), boj);
  assert.equal(pickHero([list], T), null);
  assert.equal(pickHero([{ ...cpi, t: T - 5 }], T), null);
  assert.equal(pickHero([], T), null);
});

test("лента по местным дням, отсчёт по частям", () => {
  const a: CalEv = { k: "fomc", t: T, imp: "high" };
  const b: CalEv = { k: "cme", t: T + 60, imp: "mid" };
  const c: CalEv = { k: "cme", t: T + 2 * DAY, imp: "mid" };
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

test("в образце — всё, что обещано: макро ведомств, листинги, экспирации, разлоки", () => {
  const r = validCal(REAL)!;
  const kinds = new Set(r.items.map((e) => e.k));
  for (const k of ["macro", "fomc", "list", "cme", "opt", "unl"]) assert.ok(kinds.has(k as CalEv["k"]), k);
  const srcs = new Set(r.items.filter((e) => e.k === "macro").map((e) => e.src));
  for (const s of ["BLS", "BEA", "CENSUS", "DOL", "ECB", "BOE", "BOJ", "FED"]) assert.ok(srcs.has(s), s);
  assert.ok(r.items.every((e) => e.t >= NOW - 8 * DAY && e.t <= NOW + 46 * DAY));
  assert.ok(pickHero(r.items.filter((e) => !isPast(e, NOW)), NOW));
});
