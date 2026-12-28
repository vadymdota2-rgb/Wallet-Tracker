/* Свойства расчёта вкладки «Копирование BSC» на тысячах случайных и враждебных
   ответов. Генератор детерминированный: нарушение воспроизводится по номеру случая. */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { bcAlive, bcNet, bcNumber, bcRoom, bcUsd, bcWallet, checkBscCopy, type BscCopyReply } from "../src/lib/bsccopy.ts";

const raw = readFileSync(new URL("./fixtures/bsccopy_tab.json", import.meta.url), "utf8");
const good = (): BscCopyReply => ({ ...(JSON.parse(raw) as BscCopyReply), wallets: [1, 2] });

function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), a | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

test("на сколько покупок хватит: целое ≥ 0, денег на это правда хватает, а на одну больше — нет", () => {
  const r = rng(1);
  for (let i = 0; i < 20_000; i++) {
    const s = good();
    s.bnb = r() * 2; s.bnb_usd = 50 + r() * 2000; s.reserve = r() * 0.05; s.set.amount_usd = { v: 1 + Math.floor(r() * 50), lo: 1, hi: 50 };
    const n = bcRoom(s), free = (s.bnb - s.reserve) * s.bnb_usd, one = s.set.amount_usd.v;
    assert.ok(n !== null && Number.isInteger(n) && n >= 0, `случай ${i}`);
    assert.ok(n === 0 || n * one <= free + 1e-6, `случай ${i}: обещаем больше, чем есть`);
    assert.ok((n + 1) * one > free - 1e-6, `случай ${i}: обещаем меньше, чем есть`);
  }
});

test("деньги на экране: знак верный, «−0.00» не бывает, от правды не дальше полцента", () => {
  const r = rng(2);
  for (let i = 0; i < 20_000; i++) {
    const v = (r() - 0.5) * 10 ** Math.floor(r() * 7 - 3);
    for (const sign of [false, true]) {
      const x = bcUsd(v, sign);
      assert.match(x, sign ? /^([+−]\d+\.\d\d|0\.00) \$$/ : /^−?\d+\.\d\d \$$/, `случай ${i}`);
      assert.doesNotMatch(x, /[−+]0\.00/);
      assert.ok(Math.abs(Number(x.replace("−", "-").replace(" $", "")) - v) <= 0.00500001, `случай ${i}: ${v} → ${x}`);
    }
    const d = { cost: Math.abs(v), got: r() * 9, mark: r() * 9 };
    assert.ok(Math.abs(bcNet(d) - (d.got + d.mark - d.cost)) < 1e-9);
  }
});

test("поля ввода: что угодно набрано — либо верное значение в пределах, либо отказ", () => {
  const r = rng(3), abc = "0123456789abcdefABCDEFxX.,-+ \n\u00a0eE٣Ω<>\"'";
  const l = { v: 5, lo: 1, hi: 50 };
  let ok = 0;
  for (let i = 0; i < 50_000; i++) {
    const s = Array.from({ length: Math.floor(r() * 6) }, () => abc[Math.floor(r() * (i % 2 ? 10 : abc.length))]).join("");
    const n = bcNumber(s, l);
    if (n !== null) { ok += 1; assert.ok(n >= 1 && n <= 50 && String(n) !== "NaN", s); }
    const w = `0x${Array.from({ length: 38 + Math.floor(r() * 4) }, () => abc[Math.floor(r() * (r() < 0.01 ? abc.length : 22))]).join("")}`;
    const a = bcWallet(w);
    if (a) assert.match(a, /^0x[0-9a-f]{40}$/); else assert.ok(!/^0x[0-9a-fA-F]{40}$/.test(w), w);
  }
  assert.ok(ok > 1000);
});

test("случайный мусор вместо ответа: не падает и не принимается", () => {
  const r = rng(4);
  const junk = (d: number): unknown => {
    const k = Math.floor(r() * 9);
    if (k < 6 || d > 3) return [null, "", "x", -1, Number.NaN, true][Math.floor(r() * 6)];
    if (k === 6) return Array.from({ length: Math.floor(r() * 4) }, () => junk(d + 1));
    return Object.fromEntries(["ok", "now", "leaders", "__proto__", "set"].filter(() => r() < 0.6).map((x) => [x, junk(d + 1)]));
  };
  for (let i = 0; i < 20_000; i++) {
    const x = junk(0);
    const got = checkBscCopy(x);
    assert.ok(got === null || (!got.ok && typeof got.error === "string"), `случай ${i}`);
    const s = good() as unknown as Record<string, unknown>, keys = Object.keys(s), k = keys[Math.floor(r() * keys.length)]!;
    s[k] = junk(0);
    const y = checkBscCopy(s);
    if (y?.ok) { bcRoom(y); bcAlive(y); }                              // принятое всегда считается без падения
  }
});
