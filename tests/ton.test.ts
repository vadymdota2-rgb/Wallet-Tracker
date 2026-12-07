/**
 * Перевод USD₮ из приложения (src/lib/ton.ts) — байт в байт как у эталонной
 * реализации @ton/core, и памятка — отдельной ячейкой по ссылке: такую
 * toncenter разбирает в decoded_forward_payload.comment, а по нему бот
 * сверяет оплату со счётом. Памятка «тут же» в теле перевода toncenter не
 * показывал — деньги приходили, а Премиум не выдавался (07.12.2026).
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { Address, beginCell, Cell } from "@ton/core";
import { jettonTransfer, parseAddr } from "../src/lib/ton.ts";

const CASES = [
  { to: "UQDAiNYvy2KUIwjEcgD1ZxPVw-CPwdk4WbBQwpVsQQ5jsO6o", from: "UQDqcX9qBQQESkmdn7Wt-BGoW3wTpSDzZ8KkqJrKNm642m61", units: 3990000n, comment: "WT-CCFWK" },
  { to: "EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDs", from: "Ef_3b03G30h2Q5-GRsr1gabrFd6gme6qdI033Sr3OPfxfuZm", units: 1n, comment: "A" },
  { to: "UQDAiNYvy2KUIwjEcgD1ZxPVw-CPwdk4WbBQwpVsQQ5jsO6o", from: "0:" + "ab".repeat(32), units: 123456789012n, comment: "WT-ZZZZZ памятка" },
];

test("перевод USD₮ — как у @ton/core, байт в байт", () => {
  for (const c of CASES) {
    const ref = beginCell()
      .storeUint(0x0f8a7ea5, 32).storeUint(0, 64).storeCoins(c.units)
      .storeAddress(Address.parse(c.to)).storeAddress(Address.parse(c.from))
      .storeBit(0).storeCoins(1n)
      .storeBit(1).storeRef(beginCell().storeUint(0, 32).storeStringTail(c.comment).endCell())
      .endCell().toBoc({ idx: false, crc32: false }).toString("base64");
    assert.equal(jettonTransfer(c), ref, c.comment);
  }
});

test("памятка — отдельной ячейкой по ссылке, текстом: её и читает toncenter", () => {
  const cell = Cell.fromBase64(jettonTransfer({ ...CASES[0]!, forwardTon: 5n }));
  const s = cell.beginParse();
  assert.equal(s.loadUint(32), 0x0f8a7ea5);
  s.loadUint(64);
  assert.equal(s.loadCoins(), 3990000n);
  s.loadAddress();
  s.loadAddress();
  assert.equal(s.loadBit(), false, "своего вложения нет");
  assert.equal(s.loadCoins(), 5n, "на уведомление получателю — forwardTon");
  assert.equal(s.loadBit(), true, "памятка — по ссылке, не в теле");
  const memo = s.loadRef().beginParse();
  assert.equal(memo.loadUint(32), 0, "текстовый комментарий");
  assert.equal(memo.loadStringTail(), "WT-CCFWK");
  assert.equal(s.remainingBits, 0);
});

test("адрес — в обоих видах, как у @ton/core; мусор — ошибка", () => {
  for (const a of ["UQDAiNYvy2KUIwjEcgD1ZxPVw-CPwdk4WbBQwpVsQQ5jsO6o", "Ef_3b03G30h2Q5-GRsr1gabrFd6gme6qdI033Sr3OPfxfuZm", "0:" + "ab".repeat(32)]) {
    const ours = parseAddr(a), ref = Address.parse(a);
    assert.equal(ours.wc, ref.workChain, a);
    assert.deepEqual(Buffer.from(ours.hash), ref.hash, a);
  }
  assert.throws(() => parseAddr("0:12"));
  assert.throws(() => parseAddr("UQDA"));
  assert.throws(() => jettonTransfer({ ...CASES[0]!, comment: "x".repeat(200) }), /длиннее/);
});
