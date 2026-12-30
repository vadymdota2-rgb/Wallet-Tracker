/*
 * Свойства (инварианты) макро-глобуса на тысячах случайных входов.
 *
 * Как у календаря: не «пример → ответ», а правила, которые обязаны
 * выполняться всегда. Генератор детерминированный (зерно SEED) — найденное
 * нарушение воспроизводится, номер случая есть в сообщении.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { COLORS, ISO2, SOURCES, hit, levelOf, invert, project, ringPath, validMacro, validShapes, wrap } from "../src/lib/macro.ts";

const SEED = 0x6e0;
const REAL = JSON.parse(readFileSync(new URL("./fixtures/macro.json", import.meta.url), "utf8")) as {
  ok: true; at: number; countries: Record<string, Record<string, unknown>>;
};
const SHAPES = validShapes(JSON.parse(readFileSync(new URL("../src/assets/globe.json", import.meta.url), "utf8")));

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

const JUNK: unknown[] = [null, undefined, "", "x", NaN, Infinity, -1, 0, 1e300, true, [], {}, "<script>", "2026-13", "g", 1.5, "USA"];

function mutate(r: () => number, c: Record<string, unknown>): Record<string, unknown> {
  const out = JSON.parse(JSON.stringify(c)) as Record<string, unknown>;
  const i = out["i"] as Record<string, Record<string, unknown>>;
  const k = Object.keys(i)[Math.floor(r() * Object.keys(i).length)]!;
  const f = ["v", "p", "at", "pat", "d", "x", "m", "l", "n", "s"][Math.floor(r() * 10)]!;
  const x = r();
  if (x < 0.2) out["c"] = JUNK[Math.floor(r() * JUNK.length)];
  else if (x < 0.35) out[["x", "xl", "xm", "ph"][Math.floor(r() * 4)]!] = JUNK[Math.floor(r() * JUNK.length)];
  else i[k]![f] = JUNK[Math.floor(r() * JUNK.length)];
  return out;
}

test("validMacro не падает и отдаёт только годные страны, второй прогон ничего не меняет", () => {
  const r = rng(SEED);
  for (let n = 0; n < 2000; n++) {
    const countries: Record<string, unknown> = {};
    for (const [k, c] of Object.entries(REAL.countries)) if (r() < 0.8) countries[r() < 0.05 ? "XXX" : k] = r() < 0.3 ? mutate(r, c) : c;
    const raw = r() < 0.05 ? JUNK[Math.floor(r() * JUNK.length)] : { ok: true, at: REAL.at, countries };
    const got = validMacro(raw);
    if (!got) continue;
    for (const [code, c] of Object.entries(got.countries)) {
      assert.ok(Object.hasOwn(ISO2, code), `случай ${n}`);
      assert.ok(COLORS.includes(c.c), `случай ${n}`);
      assert.equal(c.x === undefined, c.c === "n", `случай ${n}`);
      for (const x of [c.x, c.xl, c.xm]) assert.ok(x === undefined || (Number.isInteger(x) && x >= 0 && x <= 100), `случай ${n}`);
      for (const ind of Object.values(c.i)) {
        assert.ok(Number.isFinite(ind.v) && Number.isFinite(ind.p) && [-1, 0, 1].includes(ind.d), `случай ${n}`);
        assert.ok(ind.pat < ind.at, `случай ${n}`);
        assert.ok(Math.abs(ind.m) <= 1 && SOURCES.includes(ind.s), `случай ${n}`);
        assert.equal(ind.l === undefined, ind.n === undefined, `случай ${n}`);
        const lv = levelOf(ind);
        assert.ok(lv === null ? ind.l === undefined : Math.abs(ind.l!) <= 1, `случай ${n}`);
      }
    }
    assert.deepEqual(validMacro(got), got, `случай ${n}`);
  }
});

test("проекция: видимая точка лежит в круге и возвращается обратно", () => {
  const r = rng(SEED + 1);
  for (let n = 0; n < 5000; n++) {
    const lon = r() * 360 - 180;
    const lat = r() * 170 - 85;
    const l0 = r() * 360 - 180;
    const t0 = r() * 120 - 60;
    const p = project(lon, lat, l0, t0);
    assert.ok(Math.hypot(p.x, p.y) <= 1 + 1e-9, `случай ${n}`);
    if (p.front && Math.hypot(p.x, p.y) < 0.999) {
      const back = invert(p.x, p.y, l0, t0)!;
      assert.ok(Math.abs(wrap(back[0] - lon)) < 1e-6 && Math.abs(back[1] - lat) < 1e-6, `случай ${n}`);
    }
  }
});

test("контуры на экране — всегда в круге; под пальцем — только страна из контуров", () => {
  const r = rng(SEED + 2);
  for (let n = 0; n < 60; n++) {
    const l0 = r() * 360 - 180;
    const t0 = r() * 80 - 40;
    for (const s of SHAPES) {
      for (const ring of s.r) {
        const pts = ringPath(ring, l0, t0);
        if (pts) assert.ok(pts.every(([x, y]) => Math.hypot(x, y) <= 1 + 1e-9), `случай ${n} ${s.id}`);
      }
    }
  }
  // Под точкой глобуса — либо ничего, либо страна из контуров (а не выдумка).
  const ids = new Set(SHAPES.map((x) => x.id));
  for (let n = 0; n < 3000; n++) {
    const id = hit(SHAPES, r() * 360 - 180, r() * 170 - 85);
    assert.ok(id === "" || (ids.has(id) && Object.hasOwn(ISO2, id)), `случай ${n}: ${id}`);
  }
});
