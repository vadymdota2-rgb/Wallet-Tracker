/*
 * Свойства (инварианты) проверки ответа «Автоторговли» на тысячах случайных
 * входов — как у карточки халвинга (halving.props.test.ts).
 *
 * Не «пример → ответ», а правила, которые обязаны выполняться всегда:
 * проверка никогда не бросает; годный ответ, испорченный в одном рисуемом
 * поле, отвергается целиком; что прошло проверку — рисуется без NaN.
 * Генератор детерминированный (зерно SEED): нарушение воспроизводится по
 * номеру случая в сообщении.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { checkAccountDetail, checkAutotrade, shortInst, skipsLine, SKIP_LABELS, validAutotrade } from "../src/lib/autotrade.ts";

const SEED = 0x5eed_a070;
const CASES = Number(process.env["AUTOTRADE_PROPS"] ?? 3000);

const SUMMARY = JSON.parse(readFileSync(new URL("./fixtures/autotrade_summary.json", import.meta.url), "utf8")) as Record<string, unknown>;
const LIVE = JSON.parse(readFileSync(new URL("./fixtures/autotrade_live.json", import.meta.url), "utf8")) as Record<string, unknown>;
const GOOD: Record<string, unknown> = { ok: true, on: true, backtest: SUMMARY, running: false, started: 1, error: "", next: 3, live: LIVE,
  accounts: [{ id: "0a1b2c3d", name: "Саша", on: true, alive: true, equity: 100, opens: 0, trades: 2, net: 1.5, error: "",
    simulated: false }],
  kept: [{ wallet: `0x${"a".repeat(40)}`, trades: 5, wins: 5, pnl: 3, accounts: 1, since: 1 }] };
const DETAIL: Record<string, unknown> = { ok: true, id: "0a1b2c3d", stats: LIVE["stats"], equity_curve: LIVE["equity_curve"],
  trades: LIVE["trades"], opens: LIVE["opens"], events: ["вход"] };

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

const GARBAGE: unknown[] = [null, undefined, "", "1", "NaN", Number.NaN, Number.POSITIVE_INFINITY, -0, 1e308, true, false, [], {},
  [1, 2, 3], { x: 1 }, "0x", -1, 0.5, "<script>"];

/** Случайный мусор любой формы (глубина до 3). */
function junk(r: () => number, depth = 0): unknown {
  const k = Math.floor(r() * (depth > 2 ? 3 : 6));
  if (k === 0) return GARBAGE[Math.floor(r() * GARBAGE.length)];
  if (k === 1) return r() * 2e6 - 1e6;
  if (k === 2) return String.fromCharCode(...Array.from({ length: Math.floor(r() * 6) }, () => 32 + Math.floor(r() * 1000)));
  if (k === 3) return Array.from({ length: Math.floor(r() * 4) }, () => junk(r, depth + 1));
  return Object.fromEntries(Array.from({ length: Math.floor(r() * 4) }, (_, i) => [`k${i}`, junk(r, depth + 1)]));
}

/** Все пути к листьям объекта: ["live", "stats", "net"] и т. п. */
function leaves(v: unknown, path: (string | number)[] = []): (string | number)[][] {
  if (Array.isArray(v)) return v.flatMap((x, i) => leaves(x, [...path, i]));
  if (v !== null && typeof v === "object") return Object.entries(v).flatMap(([k, x]) => leaves(x, [...path, k]));
  return [path];
}

function setAt(o: unknown, path: (string | number)[], value: unknown): unknown {
  if (!path.length) return value;
  const [h, ...rest] = path;
  const copy: Record<string | number, unknown> = Array.isArray(o) ? [...o] as unknown as Record<number, unknown> : { ...(o as Record<string, unknown>) };
  copy[h as string] = setAt(copy[h as string], rest, value);
  return copy;
}

/** Число из ответа, которое вкладка рисует, — конечное. */
function allFinite(v: unknown): boolean {
  if (typeof v === "number") return Number.isFinite(v);
  if (Array.isArray(v)) return v.every(allFinite);
  if (v !== null && typeof v === "object") return Object.values(v).every(allFinite);
  return true;
}

test("проверка никогда не бросает и не пропускает мусор целиком", () => {
  const r = rng(SEED);
  for (let i = 0; i < CASES; i++) {
    const v = junk(r);
    assert.doesNotThrow(() => validAutotrade(v), `случай ${i}`);
    assert.doesNotThrow(() => checkAutotrade(v as { ok?: unknown } | null), `случай ${i}`);
    assert.doesNotThrow(() => checkAccountDetail(v), `случай ${i}`);
    assert.equal(validAutotrade(v), false, `случай ${i}: случайный мусор — не ответ`);
  }
});

test("годный ответ: порча числа в любом листе — либо отказ, либо всё конечное", () => {
  assert.ok(validAutotrade(GOOD));
  assert.ok(checkAccountDetail(DETAIL));
  const r = rng(SEED + 1);
  for (const [name, good, ok] of [["ответ", GOOD, (x: unknown) => validAutotrade(x)],
    ["разворот друга", DETAIL, (x: unknown) => checkAccountDetail(x) !== null && (x as { ok?: unknown }).ok === true]] as const) {
    const paths = leaves(good);
    for (let i = 0; i < CASES; i++) {
      const p = paths[Math.floor(r() * paths.length)]!;
      const bad = setAt(good, p, GARBAGE[Math.floor(r() * GARBAGE.length)]);
      if (ok(bad)) assert.ok(allFinite(bad), `${name}, случай ${i}: ${p.join(".")} — прошло с нечислом`);
    }
  }
});

test("кнопки: годный — как есть, испорчен только бэктест — без него, отказ — с причиной", () => {
  const r = rng(SEED + 2);
  for (let i = 0; i < CASES / 10; i++) {
    const bt = setAt(SUMMARY, ["full", "net"], GARBAGE[Math.floor(r() * GARBAGE.length)]);
    const got = checkAutotrade({ ...GOOD, backtest: bt } as { ok?: unknown });
    assert.ok(got !== null, `случай ${i}`);
    const b = (got as Record<string, unknown>)["backtest"];
    assert.ok(b === null || b === bt, `случай ${i}: бэктест либо снят, либо тот же`);
  }
  assert.deepEqual(checkAutotrade({ ok: false, error: "no_write" }), { ok: false, error: "no_write" });
  assert.equal(checkAutotrade({ ok: false }), null);
});

test("пропуски за сутки — по убыванию, каждая причина один раз; имя контракта — коротко и устойчиво", () => {
  const r = rng(SEED + 3);
  const codes = [...Object.keys(SKIP_LABELS), "new_code"];
  for (let i = 0; i < CASES / 10; i++) {
    const k: Record<string, number> = {};
    for (const c of codes) if (r() < 0.4) k[c] = 1 + Math.floor(r() * 50);
    const parts = skipsLine(k) ? skipsLine(k).split(" · ") : [];
    assert.equal(parts.length, Object.keys(k).length, `случай ${i}`);
    const counts = parts.map((x) => Number(x.split(" — ").pop()));
    assert.deepEqual(counts, [...counts].sort((a, b) => b - a), `случай ${i}: по убыванию`);
  }
  for (const inst of ["BTC-USDT-SWAP", "BTC-USD_UM_XPERP-310404", "BTC-USDC_UM_XPERP-1", "XYZ100-USDT-SWAP", "BTC"]) {
    assert.equal(shortInst(shortInst(inst)), shortInst(inst), inst);
    assert.ok(!shortInst(inst).includes("SWAP") && !shortInst(inst).includes("XPERP"), inst);
  }
});
