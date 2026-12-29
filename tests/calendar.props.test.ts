/*
 * Свойства (инварианты) календаря на тысячах случайных входов.
 *
 * Как у халвинга, ETF и «Страха и жадности»: не «пример → ответ», а правила,
 * которые обязаны выполняться всегда. Генератор детерминированный (зерно
 * SEED) — найденное нарушение воспроизводится, номер случая есть в сообщении.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  ITEMS_MAX, MACRO_KEY, SRC_NAME, allDay, countdownParts, groupDays, inKind, isPast, linkOk, pickHero, validCal, validEv,
  type CalKind,
} from "../src/lib/calendar.ts";
import type { CalEv } from "../src/lib/types.ts";

const SEED = 0xca1e;
const CASES = 2_000;
const REAL = JSON.parse(readFileSync(new URL("./fixtures/calendar.json", import.meta.url), "utf8")) as {
  ok: true; at: number; items: Record<string, unknown>[]; now: number;
};
const NOW = REAL.now;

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

const JUNK: unknown[] = [null, undefined, "", "x", "1e999", NaN, Infinity, -1, 0, 1e300, true, [], {}, "<script>", "\u0000",
  "https://evil.com/", "javascript:alert(1)", 1.5, -1e300, "BTC", "macro", "USD"];

function mutate(r: () => number, e: Record<string, unknown>): Record<string, unknown> {
  const out = { ...e };
  const keys = Object.keys(out).concat(["extra", "k", "t", "imp", "m", "src", "url", "title"]);
  const n = Math.floor(r() * 3);
  for (let i = 0; i < n; i++) {
    const k = keys[Math.floor(r() * keys.length)]!;
    if (r() < 0.2) delete out[k];
    else out[k] = JUNK[Math.floor(r() * JUNK.length)];
  }
  return out;
}

test("validCal не падает и отдаёт только годные события, по времени", () => {
  const r = rng(SEED);
  for (let n = 0; n < CASES; n++) {
    const items = REAL.items.filter(() => r() < 0.7).map((e) => (r() < 0.3 ? mutate(r, e) : e));
    const raw = r() < 0.05 ? JUNK[Math.floor(r() * JUNK.length)] : { ok: true, at: REAL.at, items };
    const got = validCal(raw);
    if (!got) continue;
    for (let i = 1; i < got.items.length; i++) assert.ok(got.items[i - 1]!.t <= got.items[i]!.t, `случай ${n}`);
    assert.ok(got.items.length <= ITEMS_MAX);
    for (const e of got.items) {
      assert.ok(Number.isInteger(e.t), `случай ${n}`);
      assert.ok(["high", "mid", "low"].includes(e.imp), `случай ${n}`);
      if (e.k === "macro") assert.ok(MACRO_KEY[e.m ?? ""] && SRC_NAME[e.src ?? ""], `случай ${n}`);
      if (e.url !== undefined) assert.ok(linkOk(e.url), `случай ${n}: ${e.url}`);
      for (const v of [e.n, e.mp, e.px, e.usd]) if (v !== undefined) assert.ok(Number.isFinite(v) && v >= 0, `случай ${n}`);
      // Проверка повторяется сама: годное событие остаётся тем же.
      assert.deepEqual(validEv(e), e, `случай ${n}`);
    }
    // И весь ответ: второй прогон ничего не меняет.
    assert.deepEqual(validCal(got), got, `случай ${n}`);
  }
});

test("фильтры делят ленту без потерь, прошедшее и будущее — тоже", () => {
  const r = rng(SEED + 1);
  const all = validCal(REAL)!.items;
  for (let n = 0; n < 300; n++) {
    const now = NOW + Math.floor((r() - 0.5) * 60 * 86400);
    const items = all.filter(() => r() < 0.8);
    const parts: CalKind[] = ["macro", "opt", "unl", "list"];
    const counted = parts.reduce((s, k) => s + items.filter((e) => inKind(e, k)).length, 0);
    assert.equal(counted, items.length, `случай ${n}`);
    const past = items.filter((e) => isPast(e, now));
    const next = items.filter((e) => !isPast(e, now));
    assert.equal(past.length + next.length, items.length);
    const hero = pickHero(next, now);
    if (hero) {
      assert.ok(hero.t > now && hero.k !== "list", `случай ${n}`);
      // Нашлось важное на час — оно и в шапке.
      const important = next.find((e) => e.imp === "high" && !allDay(e) && e.t > now && e.k !== "list");
      if (important) assert.equal(hero, important, `случай ${n}`);
    } else {
      assert.ok(!next.some((e) => e.t > now && e.k !== "list"), `случай ${n}`);
    }
    const days = groupDays(items);
    assert.equal(days.reduce((s, [, list]) => s + list.length, 0), items.length);
    for (let i = 1; i < days.length; i++) assert.ok(days[i - 1]![0] < days[i]![0]);
  }
});

test("отсчёт всегда складывается обратно в секунды", () => {
  const r = rng(SEED + 2);
  for (let n = 0; n < 1000; n++) {
    const sec = Math.floor(r() * 90 * 86400);
    const { d, h, m, s } = countdownParts(sec);
    assert.equal(d * 86400 + h * 3600 + m * 60 + s, sec);
    assert.ok(h < 24 && m < 60 && s < 60);
  }
});

test("годное событие — то, что строит сервер", () => {
  for (const e of REAL.items) assert.notEqual(validEv(e), null, JSON.stringify(e));
  const one = REAL.items[0] as unknown as CalEv;
  assert.deepEqual(validEv(one), validEv(JSON.parse(JSON.stringify(one))));
});
