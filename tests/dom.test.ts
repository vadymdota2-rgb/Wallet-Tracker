/* Альтсезон — проверка ответа и расчёты: npm test (node --test). */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  CLOCK_LAG, MCAP_FROM, MCAP_MAX_AGE, MCAP_STALE, MIN_BASKET, mcapOld, byWeek, nearestIdx, PX_FROM, STALE_DAYS, mcapAgo, mcapWindow, rebase, validMcap, ago, altStats, beat, change, daysOld, ebStats, everyNth, seasonOf, series, thin, validDom, vsBtc, windowOf,
  type DomDay, type McapDay, pickedRange, rangesFor,
} from "../src/lib/dom.ts";

const DAY = 86_400;
const T0 = 1_700_006_400; // 15 ноября 2023 г.
const NOW = T0 + 400 * DAY;

/** n дней с T0: индекс, сила, ETH/BTC и цена — от номера дня. */
function rows(n: number, idx: (i: number) => number | null = () => 50): DomDay[] {
  return Array.from({ length: n }, (_, i): DomDay => {
    const v = idx(i);
    return [T0 + i * DAY, v, 100 + i, 0.03 + i / 1e5, 30_000 + i, v === null ? null : 50];
  });
}
const TIERS = [[25, 80, 25], [50, 74, 50], [100, 62, 100]];
const reply = (r: DomDay[] = rows(300)) => ({
  ok: true, rows: r, coins: [["NEAR", 158.3], ["ETH", -5]], btc90: 24.2, tiers: TIERS, n: 50, by: "Hyperliquid", at: NOW,
});

test("validDom: годный ответ — копия только с известными полями", () => {
  const v = validDom({ ...reply(), extra: "<b>" }, NOW);
  assert.ok(v);
  assert.equal(v.rows.length, 300);
  assert.deepEqual(v.coins, [["NEAR", 158.3], ["ETH", -5]]);
  assert.equal(v.btc90, 24.2);
  assert.equal(v.n, 50);
  assert.deepEqual(v.tiers, TIERS);
  assert.equal("extra" in v, false);
  assert.equal("by" in v, false);
});

test("validDom: старые ответы (доли CoinMarketCap, прежний расчёт без корзины) и чужие — не годятся", () => {
  const old = { ok: true, t0: 1367193600, rows: [[2e6, 58, 11, 2e5, 0.03]], alt: {}, at: NOW };
  const five = { ...reply(), rows: rows(5).map((r) => r.slice(0, 5)) };
  for (const bad of [old, five, null, "x", [], { ok: false, error: "building" }, { ...reply(), ok: "true" },
    { ...reply(), at: NOW + 400 * DAY }, { ...reply(), rows: [] }, { ...reply(), rows: "x" }]) {
    assert.equal(validDom(bad, NOW), null, JSON.stringify(bad).slice(0, 60));
  }
});

test("часы телефона отстают (сбились после разрядки): ответ сервера годен, дни сверяются с его временем", () => {
  // Телефон думает, что сейчас на 10 дней раньше, — данные всё равно на экране.
  assert.ok(validDom(reply(), NOW - 10 * DAY));
  const m = { ok: true, btc: [57.49, 57.21], eth: [11.2, 11.4], alt: [42.51, 42.79], cap: [2.85e12, null], at: NOW,
    hist: [[NOW - NOW % DAY - DAY, 2.8e12, 57, 11], [NOW - NOW % DAY, 2.85e12, 57.49, 11.2]] };
  const v = validMcap(m, NOW - 10 * DAY);
  assert.equal(v?.hist.length, 2);
  // А день позже времени самого ответа — по-прежнему подделка.
  const late = rows(5);
  late[4] = [NOW - (NOW % DAY) + 3 * DAY, ...late[4]!.slice(1)] as typeof late[number];
  assert.ok(validDom({ ...reply(), rows: late, at: NOW + 2 * DAY }, NOW + 10 * DAY), "начало суток и по порядку — годен");
  assert.equal(validDom({ ...reply(), rows: late }, NOW + 10 * DAY), null);
  assert.deepEqual(validMcap({ ...m, hist: [m.hist[0], [NOW - (NOW % DAY) + 2 * DAY, 2.9e12, 57, 11]] }, NOW + 10 * DAY)?.hist, []);
  assert.equal(CLOCK_LAG, 366 * DAY);
});

test("validDom: любая ошибка в днях — ответ не годится", () => {
  const ok = rows(5);
  const cases: unknown[][] = [
    [[PX_FROM - DAY, 50, 100, 0.03, 30_000, 50]],               // раньше цен Hyperliquid
    [[T0 + 5, 50, 100, 0.03, 30_000, 50]],                      // не начало суток
    [ok[1], ok[0]],                                             // не по порядку
    [ok[0], ok[0]],                                             // повтор
    [[T0, 101, 100, 0.03, 30_000, 50]], [[T0, 50.5, 100, 0.03, 30_000, 50]], [[T0, -1, 100, 0.03, 30_000, 50]],
    [[T0, 50, 0, 0.03, 30_000, 50]], [[T0, 50, Infinity, 0.03, 30_000, 50]], [[T0, 50, 100, 11, 30_000, 50]],
    [[T0, 50, 100, 0.03, 0, 50]], [[T0, 50, 100, 0.03, 30_000]], [[T0, "50", 100, 0.03, 30_000, 50]],
    [[NOW + 3 * DAY, 50, 100, 0.03, 30_000, 50]],
    // Корзина: индекс без неё, она без индекса, горстка монет, дробь, лишняя колонка.
    [[T0, 50, 100, 0.03, 30_000, null]], [[T0, null, 100, 0.03, 30_000, 50]],
    [[T0, 50, 100, 0.03, 30_000, MIN_BASKET - 1]], [[T0, 50, 100, 0.03, 30_000, 40.5]], [[T0, 50, 100, 0.03, 30_000, 201]],
    [[T0, 50, 100, 0.03, 30_000, 50, 1]],
  ];
  for (const r of cases) assert.equal(validDom({ ...reply(), rows: r }, NOW), null, JSON.stringify(r));
  // Индекса (а с ним и корзины) и ETH/BTC может не быть — это годится.
  assert.ok(validDom({ ...reply(), rows: [[T0, null, 100, null, 30_000, null]] }, NOW));
  // Дни до корзины (ETH/BTC с 2020 г.) — без силы альтов: тоже годятся.
  assert.ok(validDom({ ...reply(), rows: [[T0, null, null, 0.03, 30_000, null]] }, NOW));
  assert.ok(validDom({ ...reply(), rows: [[T0, 50, 100, 0.03, 30_000, MIN_BASKET]] }, NOW));
});

test("validDom: битая монета просто не попадает в список", () => {
  const v = validDom({ ...reply(), coins: [["NEAR", 1], ["<img>", 2], ["X", "3"], ["Y", -101], ["Z"], "q", ["OK", 1e7], ["kPEPE", 5]], btc90: "x", n: 1.5 }, NOW);
  assert.ok(v);
  assert.deepEqual(v.coins, [["NEAR", 1], ["kPEPE", 5]]);
  assert.equal(v.btc90, null);
  assert.equal(v.n, 2);
});

test("validDom: битая ширина рынка просто не попадает в ответ", () => {
  const v = validDom({ ...reply(), tiers: [[25, 80, 25], [25, 80, 26], [25, 80.5, 25], [0, 1, 0], [50, null, 3], [100, 101, 100], "x", [1, 2]] }, NOW);
  assert.ok(v);
  assert.deepEqual(v.tiers, [[25, 80, 25], [50, null, 3]]);
  assert.deepEqual(validDom({ ...reply(), tiers: "x" }, NOW)?.tiers, []);
  const { tiers: _, ...none } = reply();
  assert.deepEqual(validDom(none, NOW)?.tiers, []);
});

test("seasonOf: границы зон", () => {
  assert.deepEqual([0, 25, 26, 74, 75, 100].map(seasonOf), [0, 0, 1, 1, 2, 2]);
});

test("series, ago, change", () => {
  const r = rows(100, (i) => (i < 10 ? null : i));
  const s = series(r, 1);
  assert.equal(s.length, 90);
  assert.deepEqual(s[0], [T0 + 10 * DAY, 10]);
  assert.deepEqual(ago(s, 1), [T0 + 98 * DAY, 98]);
  assert.deepEqual(ago(s, 30), [T0 + 69 * DAY, 69]);
  assert.equal(ago(s, 1000), null);
  assert.equal(ago([], 1), null);
  assert.ok(Math.abs(change(series(r, 2), 30)! - ((199 / 169 - 1) * 100)) < 1e-9);
  assert.equal(change(s, 1000), null);
  // Пропуск в ряду: берётся ближайший день не позже.
  const gap: [number, number][] = [[T0, 1], [T0 + 5 * DAY, 2], [T0 + 10 * DAY, 4]];
  assert.deepEqual(ago(gap, 3), [T0 + 5 * DAY, 2]);
});

test("altStats: дни в зонах, максимум, год, сколько подряд в нынешней зоне", () => {
  // 400 дней: первые 30 — альтсезон (90), дальше — нейтрально (50), последние 20 — сезон биткоина (10).
  const r = rows(400, (i) => (i < 30 ? 90 : i < 380 ? 50 : 10));
  const st = altStats(series(r, 1))!;
  assert.deepEqual(st.cnt, [20, 350, 30]);
  assert.equal(st.n, 400);
  assert.deepEqual(st.max, [T0, 90]);
  // Год — последние 365 суток: альтсезона в нём нет.
  assert.equal(st.hi[1], 50);
  assert.equal(st.lo[1], 10);
  assert.equal(st.run, 20);
  assert.equal(altStats([]), null);
});

test("ebStats: рост, максимум, минимум, сколько дней было выше", () => {
  const r = rows(400);
  const st = ebStats(series(r, 3))!;
  assert.deepEqual(st.cur, [T0 + 399 * DAY, 0.03 + 399 / 1e5]);
  assert.deepEqual(st.hi, st.cur);
  assert.equal(st.lo[1], 0.03);
  assert.equal(st.above, 0);
  assert.equal(st.ch.length, 3);
  assert.ok(st.ch.every((x) => x !== null && x > 0));
  assert.equal(ebStats(series(rows(59), 3)), null);
});

test("thin: не больше max точек, последняя — всегда", () => {
  const s = Array.from({ length: 2000 }, (_, i) => i);
  const t = thin(s, 600);
  assert.ok(t.length <= 601);
  assert.equal(t[t.length - 1], 1999);
  assert.deepEqual(thin([1, 2, 3], 600), [1, 2, 3]);
  assert.deepEqual(thin([], 600), []);
});

test("windowOf: год, три года, вся история", () => {
  const s = series(rows(1200), 2);
  assert.equal(windowOf(s, "365").length, 365);
  assert.equal(windowOf(s, "1095").length, 1095);
  assert.equal(windowOf(s, "all").length, 1200);
  assert.deepEqual(windowOf([], "365"), []);
});

test("beat: обогнали и отстали", () => {
  assert.deepEqual(beat([["A", 30], ["B", 10], ["C", 20]], 20), { up: 1, dn: 2 });
  assert.deepEqual(beat([], 0), { up: 0, dn: 0 });
});

test("daysOld: сколько полных суток с последнего дня; день из будущего — ноль", () => {
  const r = rows(10);
  const last = r[r.length - 1]![0];
  assert.equal(daysOld(r, last + 3600), 0);
  assert.equal(daysOld(r, last + 3 * DAY + 5), 3);
  assert.equal(daysOld(r, last - 2 * DAY), 0);
  assert.equal(daysOld([], NOW), 0);
  assert.equal(STALE_DAYS, 2);
});

test("everyNth: раз в n суток от последней точки", () => {
  const s: [number, number][] = Array.from({ length: 15 }, (_, i) => [T0 + i * DAY, i]);
  assert.deepEqual(everyNth(s, 7).map((p) => p[1]), [14, 7, 0]);
  assert.deepEqual(everyNth([], 7), []);
});

test("byWeek: раз в неделю по датам, и там, где история уже понедельная", () => {
  // 10 недель по неделям, затем 15 дней подряд — как хранит сервер.
  const s: McapDay[] = [
    ...Array.from({ length: 10 }, (_, i): McapDay => [T0 + i * 7 * DAY, 1e12, 50, null]),
    ...Array.from({ length: 15 }, (_, i): McapDay => [T0 + (70 + i) * DAY, 1e12, 50, 15]),
  ];
  const w = byWeek(s);
  assert.equal(w[0], s[s.length - 1]);
  for (let i = 1; i < w.length; i++) assert.ok(w[i - 1]![0] - w[i]![0] >= 7 * DAY);
  assert.deepEqual(w.map((d) => (d[0] - T0) / DAY), [84, 77, 70, 63, 56, 49, 42, 35, 28, 21, 14, 7, 0]);
  assert.deepEqual(byWeek([]), []);
});

test("validMcap: доминация — годная копия, подделки и сбои — null", () => {
  const ok = { ok: true, btc: [57.49, 57.21], eth: [11.2, 11.4], alt: [42.51, 42.79], alt_ns: 33.39, usdt: 6.32,
    cap: [2.85e12, 2.9e12], by: "CoinMarketCap", at: NOW, key: "x" };
  const v = validMcap(ok, NOW);
  assert.deepEqual(v, { ok: true, btc: [57.49, 57.21], eth: [11.2, 11.4], alt: [42.51, 42.79], altNs: 33.39, usdt: 6.32, cap: [2.85e12, 2.9e12], hist: [], at: NOW });
  for (const bad of [null, { ok: false, error: "no_key" }, { ...ok, ok: "true" }, { ...ok, at: NOW + 400 * DAY },
    { ...ok, btc: [0, 1] }, { ...ok, btc: [101, 1] }, { ...ok, btc: ["57", 1] }, { ...ok, alt: [10, null] },
    { ...ok, btc: [80, null], alt: [20, null], eth: [30, null] }, { ...ok, cap: [5, null] }, { ...ok, cap: "x" }, { ...ok, eth: [11] }]) {
    assert.equal(validMcap(bad, NOW), null, JSON.stringify(bad).slice(0, 80));
  }
  // Битые необязательные части — просто пропадают.
  const w = validMcap({ ...ok, btc: [57.49, "x"], alt_ns: 50, usdt: 60, cap: [2.85e12, -1] }, NOW)!;
  assert.deepEqual([w.btc, w.altNs, w.usdt, w.cap], [[57.49, null], null, null, [2.85e12, null]]);
});

test("rebase: первая точка окна — 100, дальше — во столько же раз", () => {
  assert.deepEqual(rebase([[1, 4], [2, 2], [3, 8]]), [[1, 100], [2, 50], [3, 200]]);
  assert.deepEqual(rebase([]), []);
  assert.deepEqual(rebase([[1, 0], [2, 5]]), []);
});

test("validMcap: история рынка — годная целиком, битый день — истории нет, а доли есть", () => {
  const base = { ok: true, btc: [57.49, 57.21], eth: [11.2, 11.4], alt: [42.51, 42.79], alt_ns: 33.39, usdt: 6.32, cap: [2.85e12, 2.9e12], at: NOW };
  const h = Array.from({ length: 400 }, (_, i) => [T0 + i * DAY, 1e12 + i * 1e9, 50 + i / 100, i < 10 ? null : 15]);
  const v = validMcap({ ...base, hist: h }, NOW)!;
  assert.equal(v.hist.length, 400);
  assert.deepEqual(v.hist[0], [T0, 1e12, 50, null]);
  for (const bad of [
    [[T0, 1e12, 50, null], [T0, 1e12, 50, null]],                 // повтор дня
    [[T0 + DAY, 1e12, 50, null], [T0, 1e12, 50, null]],          // не по порядку
    [[T0 + 5, 1e12, 50, null], [T0 + DAY, 1e12, 50, null]],      // не начало суток
    [[MCAP_FROM - DAY, 1e12, 50, null], [T0, 1e12, 50, null]],   // до 2013 г.
    [[T0, 1e12, 101, null], [T0 + DAY, 1e12, 50, null]],         // доля больше 100
    [[T0, 1e12, 60, 50], [T0 + DAY, 1e12, 50, null]],            // BTC + ETH больше 100
    [[T0, "1e12", 50, null], [T0 + DAY, 1e12, 50, null]],
    [[T0, 1e12, 50, null]],                                     // одна точка — не история
    "x",
  ]) {
    const w = validMcap({ ...base, hist: bad }, NOW);
    assert.ok(w, JSON.stringify(bad).slice(0, 60));
    assert.deepEqual(w.hist, [], JSON.stringify(bad).slice(0, 60));
  }
});

test("mcapAgo и mcapWindow: точка n суток назад и окно истории", () => {
  const h = Array.from({ length: 800 }, (_, i): [number, number, number, number | null] => [T0 + i * DAY, 1e12 + i, 50, null]);
  assert.equal(mcapAgo(h, 7)![0], T0 + 792 * DAY);
  assert.equal(mcapAgo(h, 365)![0], T0 + 434 * DAY);
  assert.equal(mcapAgo(h, 1000), null);
  assert.equal(mcapAgo([], 1), null);
  // От времени ответа, а не от последнего дня истории: история — по вчерашний
  // день (последний — T0 + 799), ответ — сегодня днём; «7 дней» — за 7 суток
  // от ответа (день 793), а не за 8 (792).
  const at = T0 + 800 * DAY + 12 * 3600;
  assert.equal(mcapAgo(h, 7, at)![0], T0 + 793 * DAY);
  assert.equal(mcapAgo(h, 365, at)![0], T0 + 435 * DAY);
  assert.equal(mcapWindow(h, "365").length, 365);
  assert.equal(mcapWindow(h, "all").length, 800);
  assert.deepEqual(mcapWindow([], "1095"), []);
});

test("nearestIdx: ближайшая по времени точка, и там, где история редкая", () => {
  const ts = [0, 7, 14, 15, 16];
  assert.equal(nearestIdx(ts, -5), 0);
  assert.equal(nearestIdx(ts, 3), 0);
  assert.equal(nearestIdx(ts, 4), 1);
  assert.equal(nearestIdx(ts, 3.5), 0);
  assert.equal(nearestIdx(ts, 14.4), 2);
  assert.equal(nearestIdx(ts, 15), 3);
  assert.equal(nearestIdx(ts, 99), 4);
  assert.equal(nearestIdx([5], 1), 0);
  assert.equal(nearestIdx([], 1), -1);
});

test("vsBtc: монета, упавшая почти до нуля (−100 % после округления), не ломает полосы", () => {
  assert.equal(vsBtc(10, 10), 0);
  assert.ok(vsBtc(50, 0) > 0 && vsBtc(-50, 0) < 0);
  const crash = vsBtc(-100, 20);
  assert.ok(Number.isFinite(crash) && crash < vsBtc(-99, 20));
  // Ширина полосы — доля от лучшей: числа, а не NaN.
  const span = Math.max(0.01, ...[-100, 30, 5].map((p) => Math.abs(vsBtc(p, 20))));
  for (const p of [-100, 30, 5]) assert.ok(Number.isFinite(vsBtc(p, 20) / span));
});

test("доминация: старше 3 ч — экран говорит, от какого она времени; предел возраста — тот же, что у сервера", () => {
  const at = 1_800_000_000;
  assert.equal(mcapOld(at, at + MCAP_STALE), false);
  assert.equal(mcapOld(at, at + MCAP_STALE + 1), true);
  assert.equal(mcapOld(at, at), false);
  assert.equal(MCAP_STALE, 3 * 3600);
  // Сервер не отдаёт ответ старше STALE_MAX, устройство — копию старше MCAP_MAX_AGE: одно и то же.
  const py = readFileSync(new URL("../wt_mcap.py", import.meta.url), "utf8");
  assert.match(py, /^STALE_MAX = 3 \* 86400$/m);
  assert.equal(MCAP_MAX_AGE, 3 * 86_400);
});

test("тексты экрана: число не отрывается от слова, французские «:» и «;» — от слова, у китайского и японского — без пробелов у числа (16 языков)", () => {
  const i18n = JSON.parse(readFileSync(new URL("../tools/i18n.json", import.meta.url), "utf8")) as
    Record<string, Record<string, string>>;
  const keys = Object.keys(i18n).filter((k) => k.startsWith("dm_"));
  assert.ok(keys.length > 70);
  for (const key of keys) {
    for (const [lang, text] of Object.entries(i18n[key]!)) {
      // За числом — неразрывный пробел («{n} дн.»), а не обычный: перенос не разрывает их.
      assert.doesNotMatch(text, /\{[nabpkm]\} (?=[\p{L}%])/u, `${key}.${lang}`);
      if (lang === "fr") assert.doesNotMatch(text, / [:;?!»]|« /, `${key}.fr`);
      if (lang === "zh" || lang === "ja") {
        assert.doesNotMatch(text, /[\u3040-\u30ff\u4e00-\u9fff][ \u00a0]\{[nabpkm]\}|\{[nabpkm]\}[ \u00a0][\u3040-\u30ff\u4e00-\u9fff]/u, `${key}.${lang}`);
        assert.doesNotMatch(text, /[。，：；！？] /, `${key}.${lang}`);
      }
    }
  }
  assert.match(i18n["dm_old"]!["zh"]!, /已\{n\}天/);
  assert.equal(i18n["dm_old"]!["ru"]!.includes("{n}\u00a0дн."), true);
});

test("сроки графика — только те, что покрывает история (год у бесплатного CoinMarketCap — без «3г», «5л» и «Всё»)", () => {
  const D = 86_400;
  const M = ["365", "1095", "1825", "all"] as const;
  assert.deepEqual(rangesFor(M, 0), ["365"]);
  assert.deepEqual(rangesFor(M, 365 * D), ["365"]); // ровно год — «3г» дал бы тот же год
  assert.deepEqual(rangesFor(M, 366 * D), ["365", "1095"]);
  assert.deepEqual(rangesFor(M, 1095 * D), ["365", "1095"]);
  assert.deepEqual(rangesFor(M, 1096 * D), ["365", "1095", "1825"]);
  assert.deepEqual(rangesFor(M, 1826 * D), ["365", "1095", "1825", "all"]);
  assert.deepEqual(rangesFor(["365", "1095", "all"] as const, 1250 * D), ["365", "1095", "all"]);
  // Выбор, которого нет (сохранён, когда история была длиннее), — самый длинный из есть.
  assert.equal(pickedRange(["365"], "all"), "365");
  assert.equal(pickedRange(["365", "1095"], "1825"), "1095");
  assert.equal(pickedRange(["365", "1095"], "365"), "365");
});

test("история доминации: день не из четырёх чисел — истории нет (графика нет), остальной ответ годен", () => {
  const MC = { ok: true, btc: [57.49, 57.21], eth: [11.2, 11.4], alt: [42.51, 42.79], cap: [2.85e12, null], at: NOW,
    hist: [[NOW - NOW % DAY - DAY, 2.8e12, 57, 11], [NOW - NOW % DAY, 2.85e12, 57.49, 11.2]] };
  for (const bad of [5, [1, 2, 3], [1, 2, 3, 4, 5], "день"]) {
    const r = validMcap({ ...MC, hist: [MC.hist[0], bad] }, NOW);
    assert.ok(r, JSON.stringify(bad));
    assert.deepEqual(r.hist, [], JSON.stringify(bad));
  }
  assert.equal(validMcap(MC, NOW)!.hist.length, 2);
});
