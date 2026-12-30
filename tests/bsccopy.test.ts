/* Копирование спота на BSC: договор с сервером и расчёт строк (src/lib/bsccopy.ts).
   Образец — ответ настоящей службы (WhaleScanner, tests/fixtures/bsccopy_tab.json — тот же файл). */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { bcAlive, bcFree, bcHis, bcNet, bcNumber, bcPrice, bcPrices, bcRoom, bcUsd, bcWallet, checkBscCopy, validBscCopy, type BscCopyReply } from "../src/lib/bsccopy.ts";

type Any = Record<string, unknown>;
const raw = readFileSync(new URL("./fixtures/bsccopy_tab.json", import.meta.url), "utf8");
const good = (): BscCopyReply => ({ ...(JSON.parse(raw) as BscCopyReply), wallets: [1, 2] });

test("ответ службы принимается", () => {
  assert.deepEqual(checkBscCopy(good()), good());
  assert.ok(validBscCopy({ ...good(), me: "", bnb: null, bnb_usd: null, reserve: null, leaders: [], open: [], closed: [], skipped: [] }));
});

test("порча любого поля — ответа нет, а не мусор на экране", () => {
  let n = 0;
  const walk = (o: Any, root: Any): void => {
    for (const k of Object.keys(o)) {
      const was = o[k];
      for (const bad of [undefined, "<b>", Number.NaN, Number.POSITIVE_INFINITY, { a: 1 }]) {
        if (bad === undefined && (k === "buy_px" || k === "sell_px" || k === "his_px")) continue;      // прежняя служба цен не присылает
        if (typeof was === "string" && typeof bad === "string" && (k === "sym" || k === "why")) continue;
        o[k] = bad;
        assert.equal(checkBscCopy(root), null, `${k} = ${String(bad)}`);
        n += 1;
      }
      o[k] = was;
      if (typeof was === "object" && was !== null) walk(was as Any, root);
    }
  };
  const x = good() as unknown as Any;
  walk(x, x);
  assert.ok(n > 300);
  assert.deepEqual(x, good());
});

test("настройка вне своих пределов — ответа нет: на сумму делим", () => {
  for (const bad of [{ v: 0.5, lo: 1, hi: 5 }, { v: 6, lo: 1, hi: 5 }, { v: -1, lo: -2, hi: 5 }]) {
    for (const k of ["amount_usd", "max_above_pct"]) assert.equal(checkBscCopy({ ...good(), set: { ...good().set, [k]: bad } }), null);
  }
  assert.equal(checkBscCopy({ ...good(), set: { ...good().set, amount_usd: { v: 0, lo: 0, hi: 5 } } }), null);
  assert.ok(checkBscCopy({ ...good(), set: { ...good().set, max_above_pct: { v: 0, lo: 0, hi: 5 } } })?.ok);
});

test("отказ — с причиной, прочее — ничего", () => {
  assert.deepEqual(checkBscCopy({ ok: false, error: "no_service", x: 1, wallets: [1] }), { ok: false, error: "no_service", wallets: [1] });
  for (const w of [[1], [1, 2], [1, 3], [1, 2, 3], [1, 10], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]]) assert.deepEqual(checkBscCopy({ ...good(), wallets: w })?.wallets, w);
  for (const w of [undefined, [], [2], [2, 1], [1, 1], [1, 3, 2], [1, 11], [1, 1.5], ["1"], "1", [[1]]]) {
    assert.equal(checkBscCopy({ ...good(), wallets: w }), null);
    assert.equal(checkBscCopy({ ok: false, error: "x", wallets: w }), null);
  }
  for (const bad of [null, undefined, [], 5, "x", { ok: false }, { ok: false, error: 5, wallets: [1] }, { ok: true }]) assert.equal(checkBscCopy(bad), null);
});

test("номер для нового кошелька — наименьший свободный", () => {
  assert.deepEqual([[1], [1, 2], [1, 3], [1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]].map(bcFree), [2, 3, 2, 10, 0]);
});

test("служба на связи — отметка моложе минуты", () => {
  assert.equal(bcAlive({ ...good(), now: 1000, beat: 941 }), true);
  assert.equal(bcAlive({ ...good(), now: 1000, beat: 940 }), false);
  assert.equal(bcAlive({ ...good(), now: 30, beat: 0 }), false);
});

test("итог и деньги", () => {
  assert.equal(bcNet({ cost: 5, got: 1, mark: 6.5 }), 2.5);
  const s = { ...good(), bnb: 0.05, bnb_usd: 500, reserve: 0.005 };
  assert.equal(bcRoom(s), 4);                                        // (0,05 − 0,005) × 500 / 5 = 4,5
  assert.equal(bcRoom({ ...s, bnb: 0.001 }), 0);
  assert.equal(bcRoom({ ...s, bnb: null }), null);
  assert.equal(bcRoom({ ...s, bnb_usd: null }), null);
  assert.equal(bcRoom({ ...s, reserve: null }), null);
  assert.deepEqual([bcUsd(2.5, true), bcUsd(-0.852, true), bcUsd(5), bcUsd(-0.001, true), bcUsd(0.001, true)],
    ["+2.50 $", "−0.85 $", "5.00 $", "0.00 $", "0.00 $"]);
});

test("цены покупки и продажи (просьба владельца 29.12.2026)", () => {
  assert.deepEqual([0.00000687134, 0.0123456, 1, 12.3456, 5432.1, 4.2e-13].map(bcPrice),
    ["0.000006871 $", "0.01235 $", "1.000 $", "12.35 $", "5432.10 $", "0.0000000000004200 $"]);
  assert.equal(bcPrice(1e-40), `0.${"0".repeat(30)} $`);
  const d = good().closed[0]!;
  assert.equal(bcPrices({ ...d, buy_px: 2e-6, sell_px: 4.28e-6 }), "куплено по 0.000002000 $ → продано по 0.000004280 $ (+114 %)");
  assert.equal(bcPrices({ ...d, state: "OPEN", buy_px: 2e-6, sell_px: 1e-6 }), "куплено по 0.000002000 $ → сейчас по 0.000001000 $ (−50 %)");
  assert.equal(bcPrices({ ...d, buy_px: 2, sell_px: 2 }), "куплено по 2.000 $ → продано по 2.000 $ (0 %)");
  assert.equal(bcPrices({ ...d, buy_px: 2, sell_px: 0 }), "куплено по 2.000 $");
  assert.equal(bcPrices({ ...d, buy_px: 0, sell_px: 2 }), "");
  const { buy_px: _a, sell_px: _b, ...old } = d;
  assert.equal(bcPrices(old), "");
  assert.ok(checkBscCopy({ ...good(), closed: [old] })?.ok);
});

test("цена покупки трейдера и разница с нашей (просьба владельца 30.12.2026)", () => {
  const d = good().closed[0]!;
  assert.equal(bcHis({ ...d, buy_px: 1.056e-4, his_px: 1e-4 }), "трейдер купил по 0.0001000 $ · мы на 5.6 % дороже");
  assert.equal(bcHis({ ...d, buy_px: 0.9, his_px: 1 }), "трейдер купил по 1.000 $ · мы на 10 % дешевле");
  assert.equal(bcHis({ ...d, buy_px: 1.0004, his_px: 1 }), "трейдер купил по 1.000 $ · мы по той же цене");
  assert.equal(bcHis({ ...d, buy_px: 0, his_px: 1 }), "");
  assert.equal(bcHis({ ...d, buy_px: 1, his_px: 0 }), "");
  const { his_px: _h, ...old } = d;
  assert.equal(bcHis(old), "");
  assert.ok(checkBscCopy({ ...good(), closed: [old] })?.ok);
});

test("поля ввода", () => {
  const w = "0xd0a5eff0d988997bbef7aa3f58f5c2d46513b8a6";
  assert.equal(bcWallet(`  ${w.toUpperCase().replace("0X", "0x")}\n`), w);
  for (const bad of ["", "0x12", `${w}0`, w.slice(2), `${w} ${w}`]) assert.equal(bcWallet(bad), "");
  const l = { v: 5, lo: 1, hi: 50 };
  assert.deepEqual(["7", " 7,5 ", "1", "50"].map((x) => bcNumber(x, l)), [7, 7.5, 1, 50]);
  for (const bad of ["", "0.9", "50.1", "-5", "1e1", "5 5", "abc", "0x5"]) assert.equal(bcNumber(bad, l), null);
});
