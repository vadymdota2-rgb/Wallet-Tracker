/* «Институциональные потоки» — проверка ответа и расчёты: npm test (node --test). */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  ETF_LAUNCH, STALE_DAYS, assets, chartView, heldNow, heldSeries, snapToTrading, supplyAt, cumulative, daily, etfStats, fundDetail, fundTotals, holderRow, lastDays, minedPerDay,
  barShare, etfDayTag, etfDayWord, periodSpan, staleDays, topFunds, validEtf, weekly, xAtTime,
  type EtfCoin, type EtfDay, type EtfReply,
} from "../src/lib/etf.ts";

// Настоящий ответ сервера от 17.10.2026 — общий образец с тестами сервера и браузера.
const REAL = JSON.parse(readFileSync(new URL("./fixtures/etf.json", import.meta.url), "utf8")) as EtfReply & { now: number };
const NOW = REAL.now;
const DAY = 86_400;
const MON = 1_791_763_200; // понедельник, 12 октября 2026 г.

const clone = <T>(v: T): T => structuredClone(v);
function coin(days: EtfDay[], funds = ["IBIT", "FBTC"]): EtfCoin {
  return { funds: funds.map((t) => ({ t, n: "", aum: 1e9, hold: 10_000, fee: 0.25, cum: 0, cumc: 0 })), days, share: null };
}

test("validEtf: настоящий ответ годится, копия — только известные поля", () => {
  const v = validEtf(REAL, NOW);
  assert.ok(v);
  assert.equal(v.coins.btc!.days.length, REAL.coins.btc!.days.length);
  assert.equal(v.coins.btc!.funds.length, 13);
  assert.ok(v.holders && v.holders.length > 10);
  assert.ok(v.cme?.btc?.length);
  // Лишнее от сервера (или подменённого ответа) в копию не идёт.
  const extra = { ...clone(REAL), junk: "x".repeat(1000), __proto__: { evil: 1 } } as unknown;
  const got = validEtf(extra, NOW) as unknown as Record<string, unknown>;
  assert.equal(got["junk"], undefined);
  assert.equal(got["now"], undefined);
  assert.deepEqual(Object.keys(got).sort(), ["at", "cme", "coins", "holders", "ok"]);
  // Премии Coinbase из старых ответов и копий на телефоне в копии нет (её
  // данные нельзя показывать в приложении — условия Coinbase).
  const old = { ...clone(REAL), cbp: { btc: { days: [[REAL.at - (REAL.at % DAY), 0.1]], now: 0.1 } } } as unknown;
  assert.equal((validEtf(old, NOW) as unknown as Record<string, unknown>)["cbp"], undefined);
  // Повторная проверка копии даёт то же самое.
  assert.deepEqual(validEtf(v, NOW), v);
});

test("validEtf: мусор и испорченные потоки не годятся", () => {
  const bad: ((r: EtfReply) => unknown)[] = [
    () => null, () => "x", () => 42, () => ({}), (r) => ({ ...r, ok: false }), (r) => ({ ...r, at: 0 }),
    (r) => ({ ...r, at: NOW + 30 * DAY }), (r) => ({ ...r, coins: {} }), (r) => ({ ...r, coins: { btc: null } }),
    (r) => { r.coins.btc!.funds[0]!.t = "<b>"; return r; },
    (r) => { r.coins.btc!.funds[1]!.t = r.coins.btc!.funds[0]!.t; return r; },
    (r) => { r.coins.btc!.funds[0]!.aum = Number.NaN; return r; },
    (r) => { r.coins.btc!.funds[0]!.fee = 50; return r; },
    (r) => { (r.coins.btc!.funds[0] as unknown as Record<string, unknown>)["c"] = "USA"; return r; },
    (r) => { r.coins.btc!.days[3]![4].pop(); return r; },
    (r) => { r.coins.btc!.days[3]![1] = Infinity; return r; },
    (r) => { r.coins.btc!.days[3]![1] = 5e9; return r; }, // $5 трлн за день
    (r) => { r.coins.btc!.days[3]![0] += 3600; return r; }, // не начало суток
    (r) => { r.coins.btc!.days.reverse(); return r; },
    (r) => { r.coins.btc!.days[4]![0] = r.coins.btc!.days[3]![0]; return r; }, // один день дважды
    (r) => { r.coins.btc!.days.push([NOW - (NOW % DAY) + 10 * DAY, 1, 1, 1, r.coins.btc!.funds.map(() => null)]); return r; },
    (r) => { r.coins.btc!.days[0]![0] = ETF_LAUNCH - 30 * DAY; return r; },
    (r) => { r.coins.btc!.days[3]![4][0] = "5" as unknown as number; return r; },
    (r) => { r.coins.btc!.days = []; return r; },
    (r) => { r.coins.btc!.share = 150; return r; },
    (r) => { r.coins.btc!.through = "<script>"; return r; },
  ];
  bad.forEach((f, i) => assert.equal(validEtf(f(clone(REAL)), NOW), null, `случай ${i}`));
});

test("validEtf: испорченные дополнения пропадают, потоки остаются", () => {
  const r = clone(REAL) as unknown as Record<string, unknown>;
  r["holders"] = { IBIT: 1 }; // старый сервер присылал объект
  r["cme"] = { btc: [[1, 2, 3]] };
  const v = validEtf(r, NOW);
  assert.ok(v);
  assert.equal(v.holders, undefined);
  assert.equal(v.cme, undefined);
  // Битые строки держателей отсеиваются по одной.
  const h = clone(REAL);
  h.holders = [...h.holders!, ["<b>", "FUND", "US", "x y", 1, 0] as never, ["A", "STATE", "US", "A", 1, 0] as never];
  assert.equal(validEtf(h, NOW)!.holders!.length, REAL.holders!.length);
  assert.equal(holderRow(["Strategy", "COMPANY", "US", "MSTR", 846_000, 1_782_777_600]), true);
  assert.equal(holderRow(["Strategy", "COMPANY", "US", "MSTR", -1, 0]), false);
});

test("недели: с понедельника, суммы сохраняются", () => {
  const days: EtfDay[] = [
    [MON - 3 * DAY, 10, 1, 100, [10, null]], // пятница прошлой недели
    [MON - 1 * DAY, 0, 0, 0, [0, 0]], // воскресенье — ещё прошлая неделя
    [MON, 20, 2, 110, [15, 5]],
    [MON + 1 * DAY, -5, -1, 120, [null, -5]],
    [MON + 4 * DAY, 7, 1, 0, [7, 0]], // пятница, цены нет — остаётся прошлая
    [MON + 7 * DAY, 1, 0.1, 130, [1, 0]],
  ];
  const w = weekly(days, 2);
  assert.deepEqual(w.map((b) => [b.a, b.b, b.usd, b.px]), [
    [MON - 3 * DAY, MON - DAY, 10, 100], [MON, MON + 4 * DAY, 22, 120], [MON + 7 * DAY, MON + 7 * DAY, 1, 130],
  ]);
  assert.deepEqual(w[1]!.per, [22, 0]);
  assert.equal(w.reduce((s, b) => s + b.usd, 0), days.reduce((s, d) => s + d[1], 0));
  assert.deepEqual(daily(days, 2)[0]!.per, [10, 0]);
});

test("график: окна, по дням и по неделям, накопленное от всей истории", () => {
  const c = validEtf(REAL, NOW)!.coins.btc!;
  const end = c.days[c.days.length - 1]![0];
  assert.ok(chartView(c.days, c.funds.length, "90").every((b) => b.a === b.b)); // 90 дней — по дням
  const d30 = chartView(c.days, c.funds.length, "30");
  assert.ok(d30.length <= 30 && d30.length >= 18);
  assert.ok(d30.every((b) => b.a > end - 30 * DAY && b.a === b.b));
  const y = chartView(c.days, c.funds.length, "365");
  assert.ok(y.length >= 50 && y.length <= 54);
  const all = chartView(c.days, c.funds.length, "all");
  const total = c.days.reduce((s, d) => s + d[1], 0);
  assert.equal(Math.round(all.reduce((s, b) => s + b.usd, 0)), Math.round(total));
  // Накопленное в последнем столбце любого окна — весь поток с запуска.
  for (const r of ["30", "90", "365", "all"] as const) {
    const v = chartView(c.days, c.funds.length, r);
    assert.equal(Math.round(cumulative(v, c.days).at(-1)!), Math.round(total), r);
  }
});

test("итоги: серия, рекорды, месяцы без идущего, добыча", () => {
  const days: EtfDay[] = [
    [MON - 40 * DAY, 100, 1, 100, [100, null]], // начало сентября
    [MON - 39 * DAY, -300, -3, 100, [-300, null]],
    [MON - 10 * DAY, 50, 0.5, 100, [25, 25]], // октябрь
    [MON - 9 * DAY, -20, -0.2, 100, [-20, null]],
    [MON - 3 * DAY, 30, 0.3, 100, [30, null]],
    [MON, 40, 0.4, 100, [0, 40]],
    [MON + DAY, 50, 0.5, 100, [50, null]],
  ];
  const s = etfStats(coin(days), MON + 2 * DAY)!;
  assert.equal(s.last, days[6]);
  assert.equal(s.sign, 1);
  assert.equal(s.streak, 3);
  assert.equal(s.best[1], 100);
  assert.equal(s.worst[1], -300);
  assert.deepEqual(s.runs.up, { n: 3, at: MON - 3 * DAY });
  assert.deepEqual(s.runs.dn, { n: 1, at: MON - 39 * DAY });
  // Идущий месяц (октябрь) — не в рекордах: лучший и худший — сентябрь.
  assert.equal(s.bestM?.[1], -200);
  assert.equal(s.worstM?.[1], -200);
  assert.equal(s.d7, (30 + 40 + 50) * 1000);
  assert.equal(s.cum, (100 - 300 + 50 - 20 + 30 + 40 + 50) * 1000);
  assert.equal(s.mined, 30 * 450);
  assert.equal(s.held, 20_000);
  assert.equal(etfStats(coin([]), NOW), null);
  // Последний день без движения — серии нет (нули подряд — не серия).
  const zero = etfStats(coin([...days, [MON + 2 * DAY, 0, 0, 100, [0, null]]]), MON + 3 * DAY)!;
  assert.equal(zero.streak, 0);
  // Часы уже в ноябре, последний день — в октябре: октябрь завершён и в рекордах.
  const nov = etfStats(coin(days), Date.UTC(2026, 10, 2) / 1000)!;
  assert.equal(nov.bestM?.[1], 150);
});

test("фонды за срок: день, неделя, месяц, с запуска", () => {
  const days: EtfDay[] = [[MON - 20 * DAY, 0, 0, 0, [500, -100]], [MON - 6 * DAY, 0, 0, 0, [2, null]],
    [MON - 3 * DAY, 0, 0, 0, [7, null]], [MON, 0, 0, 0, [-3, 1]]];
  const c = coin(days);
  c.funds[0]!.cum = 9e6;
  c.funds[1]!.cum = -1e6;
  // $1 тыс. — уже движение.
  assert.deepEqual(fundTotals(c, "d").moving.map((r) => [r.f.t, r.v]), [["FBTC", 1], ["IBIT", -3]]);
  assert.equal(fundTotals(c, "d").still, 0);
  assert.deepEqual(fundTotals(c, "w").moving.map((r) => r.v), [6, 1]); // 7 суток — со вторника прошлой недели
  const m = fundTotals(c, "m");
  assert.deepEqual([m.ins, m.outs, m.span], [506, -99, 506]);
  assert.deepEqual(fundTotals(c, "all").moving.map((r) => [r.f.t, r.v]), [["IBIT", 9000], ["FBTC", -1000]]);
  assert.deepEqual(topFunds(c.funds, daily(days, 2)[0]!), [{ t: "IBIT", v: 500 }, { t: "FBTC", v: -100 }]);
  // По модулю: отток −600 крупнее притока 500.
  const b = daily([[MON, 0, 0, 0, [500, -600]]], 2)[0]!;
  assert.deepEqual(topFunds(c.funds, b, 1), [{ t: "FBTC", v: -600 }]);
  assert.deepEqual(lastDays(days, 7).map((d) => d[0]), [MON - 6 * DAY, MON - 3 * DAY, MON]);
});

test("добыча за сутки: 900 → 450 → 225 по халвингам", () => {
  assert.equal(minedPerDay(1_713_571_199), 900);
  assert.equal(minedPerDay(1_713_571_200), 450);
  assert.equal(minedPerDay(1_838_899_999), 450);
  assert.equal(minedPerDay(1_838_900_000), 225);
});

test("настоящие цифры: итог дня — сумма фондов, «с запуска» везде одно", () => {
  const c = validEtf(REAL, NOW)!.coins.btc!;
  for (const d of c.days) {
    const known = d[4].filter((v): v is number => v !== null);
    if (known.length) assert.ok(Math.abs(known.reduce((s, v) => s + v, 0) - d[1]) <= known.length, String(d[0]));
  }
  const s = etfStats(c, NOW)!;
  const funds = c.funds.reduce((sum, f) => sum + f.cum, 0);
  assert.ok(Math.abs(s.cum - funds) < 1e6, `${s.cum} ≠ ${funds}`); // до округления фондов до доллара
  assert.ok(s.held > 1_000_000 && s.held < 2_000_000);
});

test("активы фондов по дням: проверка ряда, свежесть, запас в монетах", () => {
  const v = validEtf(REAL, NOW)!;
  const c = v.coins.btc!;
  assert.equal(c.tna!.length, 364);
  // Свежая сводка: запас сейчас — по сводке (медиана последних дней), активы — по цене сейчас.
  const a = assets(c, NOW);
  const t = c.tna!.at(-1)!;
  assert.equal(a.src, "tna");
  assert.equal(a.held, heldNow(c));
  assert.equal(a.aum, a.held * c.px!);
  assert.ok(Math.abs(a.share - (a.held / supplyAt(NOW)) * 100) < 1e-9);
  assert.ok(a.share > 5 && a.share < 8);
  // Сводка старше недели — свои оценки по фондам.
  const old = structuredClone(c);
  old.tna = old.tna!.filter((d) => d[0] < t[0] - 8 * DAY);
  assert.equal(assets(old).src, "funds");
  assert.equal(assets(old).held, old.funds.reduce((s, f) => s + (f.hold ?? 0), 0));
  // Запас по дням — с первого дня сводки, кончается запасом сейчас, правдоподобный.
  const h = heldSeries(c);
  assert.equal(h[0]![0], c.tna![0]![0]);
  assert.equal(h.at(-1)![1], heldNow(c));
  assert.ok(h.every(([, b]) => b > 900_000 && b < 1_600_000));
  // День без цены — в оценку «сейчас» не идёт (на ноль не делим).
  const nopx = structuredClone(c);
  nopx.days.find((d) => d[0] === t[0])![3] = 0;
  assert.ok(Number.isFinite(heldNow(nopx)!) && heldNow(nopx)! < 1_600_000);
  // Ни у одного из последних дней сводки нет цены — оценки нет, а не чепуха.
  const blind = structuredClone(c);
  const lastTna = new Set(blind.tna!.slice(-20).map(([ts]) => ts));
  for (const d of blind.days) if (lastTna.has(d[0])) d[3] = 0;
  assert.equal(heldNow(blind), null);
  // Испорченный ряд пропадает, потоки остаются.
  for (const bad of [[[1, 2]], [[t[0], 1e20]], [[t[0], 5e10], [t[0], 5e10]], "x", [[t[0] + 1, 5e10]]]) {
    const r = structuredClone(REAL) as unknown as { coins: { btc: Record<string, unknown> } };
    r.coins.btc["tna"] = bad;
    const got = validEtf(r, NOW);
    assert.ok(got);
    assert.equal(got.coins.btc!.tna, undefined);
  }
});

test("карточка фонда: последние торговые дни, их сумма и рекорды за всю историю", () => {
  // IBIT: 3 дня потоков, FBTC в первый день не торговался (null) — этот день не его.
  const c = coin([
    [MON, 5, 0, 60_000, [10, null]],
    [MON + DAY, -7, 0, 60_000, [-3, -4]],
    [MON + 2 * DAY, 9, 0, 60_000, [9, 0]],
  ]);
  assert.deepEqual(fundDetail(c, 0), { days: [[MON, 10], [MON + DAY, -3], [MON + 2 * DAY, 9]], sum: 16, best: [MON, 10], worst: [MON + DAY, -3] });
  assert.deepEqual(fundDetail(c, 1), { days: [[MON + DAY, -4], [MON + 2 * DAY, 0]], sum: -4, best: null, worst: [MON + DAY, -4] });
  // Фонд только с притоками (и нулями): рекорда оттока нет, а не «отток 0».
  const up = coin([[MON, 5, 0, 60_000, [5, 0]], [MON + DAY, 0, 0, 60_000, [0, 0]]]);
  assert.deepEqual(fundDetail(up, 0), { days: [[MON, 5], [MON + DAY, 0]], sum: 5, best: [MON, 5], worst: null });
  // n — последние дни; рекорды — всё равно за всю историю.
  assert.deepEqual(fundDetail(c, 0, 1), { days: [[MON + 2 * DAY, 9]], sum: 9, best: [MON, 10], worst: [MON + DAY, -3] });
  // Настоящий ответ: у IBIT 60 дней, сумма — как у потоков фонда за эти дни.
  const r = validEtf(REAL, NOW)!.coins.btc!;
  const i = r.funds.findIndex((f) => f.t === "IBIT");
  const d = fundDetail(r, i, 60);
  assert.equal(d.days.length, 60);
  assert.equal(d.days.at(-1)![0], r.days.at(-1)![0]);
  assert.equal(d.sum, d.days.reduce((x, [, v]) => x + v, 0));
  assert.ok(d.best![1] > 0 && d.worst![1] < 0);
  assert.ok(r.days.every((day) => (day[4][i] ?? 0) <= d.best![1] && (day[4][i] ?? 0) >= d.worst![1]));
});

test("свежесть набора: полных суток с последнего дня", () => {
  const c = coin([[MON, 1, 0, 60_000, [1, 0]]]);
  assert.equal(staleDays(c, MON), 0);
  assert.equal(staleDays(c, MON + DAY - 1), 0);
  assert.equal(staleDays(c, MON + 4 * DAY + 3600), 4);
  assert.equal(staleDays(c, MON - DAY), 0); // часы телефона отстают — не «минус сутки»
  // Пятница → вторник после праздничного понедельника — ещё не «давно».
  const fri = MON - 3 * DAY;
  assert.ok(staleDays(coin([[fri, 1, 0, 1, [1, 0]]]), MON + DAY + 20 * 3600) <= STALE_DAYS);
  // Настоящий ответ в день образца — свежий.
  assert.ok(staleDays(validEtf(REAL, NOW)!.coins.btc!, NOW) <= STALE_DAYS);
});

test("деления оси на образце: 1-е число месяца, если торговый, — ровно на его столбце", () => {
  // Раньше деление ставилось по прямой пропорции времени, а столбцы — по
  // торговым дням: на 30 днях «1 окт.» уходило на соседний день.
  const c = validEtf(REAL, NOW)!.coins.btc!;
  for (const range of ["30", "90"] as const) {
    const view = chartView(c.days, c.funds.length, range);
    const starts = view.map((b) => b.a);
    const bw = 10;
    const xOf = (i: number) => i * bw + bw / 2;
    let firsts = 0;
    view.forEach((b, i) => {
      if (new Date(b.a * 1000).getUTCDate() !== 1) return;
      firsts++;
      assert.equal(xAtTime(starts, b.a, xOf), xOf(i), `${range}: ${new Date(b.a * 1000).toISOString()}`);
    });
    assert.ok(range === "30" || firsts >= 1, range);
    // Выходной между пятницей и понедельником — между их столбцами.
    const fri = view.findIndex((b, i) => view[i + 1] && view[i + 1]!.a - b.a === 3 * 86_400);
    assert.ok(fri >= 0);
    const sat = xAtTime(starts, view[fri]!.a + 86_400, xOf);
    assert.ok(sat > xOf(fri) && sat < xOf(fri + 1));
  }
  // За краями — по крайнему отрезку: неделя на графике «год» кончается позже
  // начала своего столбца, и деление после него не слипается с ним.
  const x10 = (i: number) => i * 10;
  assert.equal(xAtTime([100, 200], 50, x10), -5);
  assert.equal(xAtTime([100, 200, 300], 350, x10), 25);
  assert.equal(xAtTime([100], 500, x10), 0);
});

test("тексты экрана: число не отрывается от единицы, «≈» — от суммы, французское «:» — от слова (16 языков)", () => {
  const i18n = JSON.parse(readFileSync(new URL("../tools/i18n.json", import.meta.url), "utf8")) as
    Record<string, Record<string, string>>;
  for (const key of ["ef_days_n", "ef_streak_in", "ef_streak_out", "ef_old"]) {
    for (const [lang, text] of Object.entries(i18n[key]!)) {
      // За числом — неразрывный пробел или сразу единица («{n}天», «{n}일»), не обычный пробел.
      assert.doesNotMatch(text, /\{n\} /, `${key}.${lang}`);
    }
  }
  for (const [lang, text] of Object.entries(i18n["ef_cme_usd"]!)) assert.equal(text, "≈ {v}", lang);
  // Китайский и японский — без пробелов вокруг числа, как в соседних строках («连续{n}天»).
  assert.match(i18n["ef_old"]!["zh"]!, /已\{n\}天/);
  assert.match(i18n["ef_old"]!["ja"]!, /が\{n\}日間/);
  for (const [key, all] of Object.entries(i18n)) {
    if (!key.startsWith("ef_") || !all["fr"]) continue;
    assert.doesNotMatch(all["fr"], / [:;?!»]|« /, `${key}.fr`);
  }
});

test("полоска фонда — прямо пропорционально сумме, а не квадратный корень", () => {
  // Поток вчетверо меньше — полоска вчетверо короче (корень давал вдвое).
  assert.equal(barShare(-7130, 7130), 1);
  assert.equal(barShare(1782.5, 7130), 0.25);
  assert.equal(barShare(-667, 7130), 667 / 7130);
  assert.equal(barShare(0, 7130), 0);
  // Без самой длинной (нет движения) и мусор — пустая полоска, не NaN.
  for (const [v, span] of [[5, 0], [5, -1], [Number.NaN, 10], [Infinity, 10]] as const) assert.equal(barShare(v, span), 0, `${v}/${span}`);
  assert.equal(barShare(20, 10), 1); // за краем — не длиннее карточки
});

test("дайджест: день потоков ETF подписан, по UTC — и в Нью-Йорке пятница 30 октября, а не 29-е", () => {
  const FRI = Date.UTC(2026, 9, 30) / 1000; // пятница, начало суток UTC
  const tz = process.env["TZ"];
  process.env["TZ"] = "America/New_York";
  try {
    // Без UTC тот же момент в Нью-Йорке — ещё 29 октября.
    assert.equal(new Intl.DateTimeFormat("ru", { day: "numeric", month: "long" }).format(new Date(FRI * 1000)), "29 октября");
    assert.equal(etfDayWord("ru", FRI), "30 октября");
    assert.equal(etfDayTag("ru", FRI), " (30 октября)");
    assert.equal(etfDayTag("en", FRI), " (October 30)");
    assert.equal(etfDayTag("zh", FRI), "（10月30日）");
    assert.equal(etfDayTag("ja", FRI), "（10月30日）");
  } finally {
    if (tz === undefined) delete process.env["TZ"];
    else process.env["TZ"] = tz;
  }
  // Старый выпуск без дня — без пометки.
  assert.equal(etfDayTag("ru", undefined), "");
  assert.equal(etfDayTag("ru", 0), "");
});

test("запас фондов: изменение за любой срок — ровно чистые потоки, шум сводки одного дня не сдвигает «сейчас»", () => {
  const c = validEtf(REAL, NOW)!.coins.btc!;
  const h = heldSeries(c);
  const coin = new Map(c.days.map((d) => [d[0], d[2]]));
  // День к дню — поток монет этого дня (раньше «активы ÷ цена» прыгал на тысячи BTC).
  for (let i = 1; i < h.length; i++) assert.ok(Math.abs(h[i]![1] - h[i - 1]![1] - coin.get(h[i]![0])!) < 1e-6, String(h[i]![0]));
  // «За 30 дней» в разделе запаса = «чистые покупки» в спросе против добычи.
  const last = h.at(-1)!;
  const back = [...h].reverse().find(([ts]) => ts <= last[0] - 30 * DAY)!;
  assert.ok(Math.abs(last[1] - back[1] - etfStats(c, NOW)!.c30) < 1e-6);
  // Сводка за один день испорчена на 10 % — «сейчас» почти не меняется.
  const noisy = structuredClone(c);
  noisy.tna!.at(-1)![1] *= 1.1;
  assert.ok(Math.abs(heldNow(noisy)! - heldNow(c)!) / heldNow(c)! < 0.005);
  // Сводки нет — ни «сейчас», ни ряда.
  const none = structuredClone(c);
  delete none.tna;
  assert.equal(heldNow(none), null);
  assert.deepEqual(heldSeries(none), []);
});

test("деления дневного графика — на торговых днях: воскресенье — на понедельник", () => {
  const MON = Date.UTC(2026, 9, 26) / 1000;
  const days = [MON - 3 * DAY, MON, MON + DAY];
  assert.equal(snapToTrading(days, MON - DAY), MON); // вс → пн
  assert.equal(snapToTrading(days, MON - 2 * DAY), MON); // сб → пн
  assert.equal(snapToTrading(days, MON), MON);
  // Дальше трёх суток торгов нет (праздники, край графика) — деление на месте.
  assert.equal(snapToTrading(days, MON + 2 * DAY), MON + 2 * DAY);
  assert.equal(snapToTrading([MON + 5 * DAY], MON), MON);
});

test("доля фондов: по расписанию добычи, как на сервере (supply_at)", () => {
  assert.equal(supplyAt(1_713_571_767), 19_687_500);
  assert.equal(supplyAt(1_713_571_767 + 600 * 1000), 19_687_500 + 3125);
  assert.equal(supplyAt(1_713_571_767 + 600 * 220_000), 19_687_500 + 210_000 * 3.125 + 10_000 * 1.5625);
  assert.equal(supplyAt(0), 19_687_500);
});

test("запас «сейчас»: каждый день сводки переносится на сегодня потоками после него", () => {
  // 25 дней по +1 000 BTC при цене $50 000; сводка каждый день точна: 1 млн + накопленное.
  const D0 = Date.UTC(2026, 0, 5) / 1000;
  const days: EtfDay[] = Array.from({ length: 25 }, (_, i) => [D0 + i * DAY, 50_000, 1_000, 50_000, []]);
  const c: EtfCoin = {
    funds: [], days, share: null,
    tna: days.map((d, i) => [d[0], (1_000_000 + 1_000 * (i + 1)) * 50_000]),
  };
  // Сейчас — ровно 1 025 000; без переноса медиана отстала бы на ~10 дней притока.
  assert.equal(heldNow(c), 1_025_000);
  assert.deepEqual(heldSeries(c).at(-1), [days.at(-1)![0], 1_025_000]);
  assert.deepEqual(heldSeries(c)[0], [D0, 1_001_000]);
});

test("день итогов ETF: язык, которого Intl не знает, — дата ГГГГ-ММ-ДД, а не падение экрана", () => {
  assert.equal(etfDayWord("не-язык", 1_793_318_400), "2026-10-30");
});

test("пустые и неполные данные — нули и пустые списки, без NaN и падений (ревизия 27.12.2026)", () => {
  const D = 86_400;
  const empty: EtfCoin = { funds: [], days: [], share: null };
  assert.deepEqual(lastDays([], 30), []);
  assert.deepEqual(cumulative([], []), []);
  assert.equal(periodSpan(empty, "w"), null);
  assert.equal(staleDays(empty, 1_800_000_000), 0);
  assert.deepEqual(assets(empty, 1_800_000_000), { aum: 0, held: 0, share: 0, src: "funds" });
  // Фонд без запаса (новый, без отчёта SEC) — 0, а не NaN.
  const t0 = ETF_LAUNCH + 100 * D;
  const fund = { t: "XBTC", n: "", aum: 0, fee: null, cum: 0, cumc: 0 };
  const c: EtfCoin = { funds: [fund], days: [[t0, 5, 0.1, 50_000, [5]]], share: null };
  assert.deepEqual(assets(c, t0 + D), { aum: 0, held: 0, share: 0, src: "funds" });
  // День сводки, которого нет среди дней (нет цены), — не опора запаса.
  assert.equal(heldNow({ ...c, tna: [[t0 + 7 * D, 1e9]] }), null);
  // Свежая сводка, а цены нет ни в одном дне — активы по фондам, а не «сводка × 0».
  const noPx: EtfCoin = { funds: [{ ...fund, hold: 10, aum: 500_000 }], days: [[t0, 5, 0, 0, [5]]], share: null, tna: [[t0, 1e9]] };
  assert.equal(assets(noPx, t0 + D).src, "funds");
  // Столбец, где у фонда нет числа, — фонд без движения.
  assert.deepEqual(topFunds([fund, { ...fund, t: "YBTC" }], { a: t0, b: t0, usd: 5, coin: 0, px: 1, per: [5] }), [{ t: "XBTC", v: 5 }]);
});
