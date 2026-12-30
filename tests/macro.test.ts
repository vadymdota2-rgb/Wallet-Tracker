/*
 * Макро-глобус — проверка ответа и математика глобуса (src/lib/macro.ts): npm test.
 *
 * Образец ответа — tests/fixtures/macro.json: его собирает сам сервер
 * (wt_macro) из выдуманных наборов (tests/macro_fake.py), и тест
 * test_macro_api.FixtureTest следит, что образец не отстал от сервера.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import type { MacroCountry, MacroReply } from "../src/lib/types.ts";
import {
  COLORS, INDS, ISO2, LEVEL_SIGN, PHASES, RANK_MIN, SOURCES, levelOf, rankOf, whyOf, LABEL_ZOOM, ZOOM_MAX, ZOOM_MIN, center, clampZoom, dragView, hit, pinch, wheel, inRing, invert, limbArc, project, ringPath, tally, validCountry, validInd,
  validMacro, validShapes, wrap, TURN_DONE, turnStep, ALIASES, FIT_MIN, FIT_SHARE, findCountry, fitZoom, foldName,
} from "../src/lib/macro.ts";

const REAL = JSON.parse(readFileSync(new URL("./fixtures/macro.json", import.meta.url), "utf8")) as {
  ok: true; at: number; countries: Record<string, unknown>; now: number;
};
const GLOBE = JSON.parse(readFileSync(new URL("../src/assets/globe.json", import.meta.url), "utf8")) as unknown;
const IND = { v: 2.6, p: 2.9, at: "2026-11", pat: "2026-08", d: 1 as const, m: 0.5, s: "oecd" as const };
const near = (a: number, b: number, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} ≈ ${b}`);

const TALLY = { g: 6, y: 35, r: 3, n: 22 };

test("образец сервера принимается целиком", () => {
  const r = validMacro(REAL);
  assert.ok(r);
  assert.deepEqual(Object.keys(r.countries).sort(), Object.keys(REAL.countries).sort());
  assert.equal(r.at, REAL.at);
  assert.equal("now" in r, false);
  // Цвета образца — по правилу владельца (сервер): США — зелёный, Германия — красный…
  assert.deepEqual(["USA", "DEU", "JPN", "ARG", "FRA"].map((k) => r.countries[k]!.c), ["g", "r", "y", "n", "g"]);
  assert.deepEqual(tally(r), TALLY);
  // Индекс — у всех, кроме серых; у Канады всё как обычно — ровно 50.
  assert.ok(Object.values(r.countries).every((c) => (c.x === undefined) === (c.c === "n")));
  assert.deepEqual([r.countries["CAN"]!.x, r.countries["CAN"]!.xl, r.countries["CAN"]!.xm], [50, 50, 50]);
  // Источники — все четыре: Франция — инфляция Евростата, Кения — Всемирный банк,
  // Боливия — безработица МОТ (квартал к тому же кварталу год назад).
  assert.equal(r.countries["FRA"]!.i.cpi!.s, "estat");
  assert.equal(r.countries["KEN"]!.i.ip!.s, "wb");
  assert.deepEqual([r.countries["BOL"]!.i.une!.s, r.countries["BOL"]!.i.une!.pat], ["ilo", "2025-Q3"]);
  // …фазы цикла — все четыре.
  assert.deepEqual(["USA", "GBR", "DEU", "ITA", "CAN"].map((k) => r.countries[k]!.ph), ["up", "slow", "down", "rec", undefined]);
});

test("ответ не того вида — null", () => {
  for (const bad of [null, 5, "x", [], {}, { ok: false, at: 1_800_000_000, countries: {} },
    { ok: true, at: "1", countries: {} }, { ok: true, at: 1.5e9 + 0.5, countries: {} }, { ok: true, at: 5, countries: {} },
    { ok: true, at: 3e9, countries: {} }, { ok: true, at: 1_800_000_000, countries: [] }, { ok: true, at: 1_800_000_000 }]) {
    assert.equal(validMacro(bad), null, JSON.stringify(bad));
  }
  assert.deepEqual(validMacro({ ok: true, at: 1_800_000_000, countries: {} }), { ok: true, at: 1_800_000_000, countries: {} });
});

test("показатель: числа, периоды, тренд, оценки, источник; лишнее — мимо", () => {
  assert.deepEqual(validInd({ ...IND, x: "<b>" }), IND);
  assert.deepEqual(validInd({ ...IND, at: "2026-Q3", pat: "2026-Q2", d: 0 }), { ...IND, at: "2026-Q3", pat: "2026-Q2", d: 0 });
  // Уровень и норма — только вместе.
  assert.deepEqual(validInd({ ...IND, l: -0.4, n: 3.9 }), { ...IND, l: -0.4, n: 3.9 });
  assert.deepEqual(validInd({ ...IND, l: 1, n: -2, m: -1 }), { ...IND, l: 1, n: -2, m: -1 });
  for (const s of SOURCES) assert.deepEqual(validInd({ ...IND, s }), { ...IND, s });
  for (const bad of [null, 5, [], { ...IND, v: NaN }, { ...IND, p: Infinity }, { ...IND, v: "2.6" }, { ...IND, v: 2000 },
    { ...IND, at: "2026-13" }, { ...IND, at: "2026-Q5" }, { ...IND, pat: 5 }, { ...IND, at: 5 }, { ...IND, pat: "2026-11" },
    { ...IND, pat: "2026-12" }, { ...IND, d: 2 }, { ...IND, d: "1" }, { ...IND, d: undefined },
    { ...IND, m: 1.01 }, { ...IND, m: -1.01 }, { ...IND, m: NaN }, { ...IND, m: "0.5" }, { ...IND, m: undefined },
    { ...IND, s: "imf" }, { ...IND, s: undefined }, { ...IND, s: 1 },
    { ...IND, l: 0.5 }, { ...IND, n: 3 }, { ...IND, l: 1.5, n: 3 }, { ...IND, l: "0.5", n: 3 }, { ...IND, l: 0.5, n: 2000 },
    { ...IND, l: 0.5, n: NaN }, { ...IND, l: null, n: 3 }]) {
    assert.equal(validInd(bad), null, JSON.stringify(bad));
  }
});

test("лучше или хуже нормы: половина обычного разброса — уже не «около»", () => {
  assert.equal(LEVEL_SIGN, 0.25);
  assert.deepEqual([0.25, 0.24, 0, -0.24, -0.25, 1, -1].map((l) => levelOf({ ...IND, l, n: 1 })), [1, 0, 0, 0, -1, 1, -1]);
  assert.equal(levelOf(IND), null);
});

test("страна: известный код, цвет из четырёх, показатели — только известные", () => {
  const good = { c: "g", x: 71, i: { cpi: IND, une: IND } };
  assert.deepEqual(validCountry("USA", good), good);
  assert.deepEqual(validCountry("USA", { ...good, xl: 0, xm: 100 }), { ...good, xl: 0, xm: 100 });
  assert.deepEqual(validCountry("USA", { c: "n", i: { cpi: IND }, xm: 40 }), { c: "n", i: { cpi: IND }, xm: 40 });
  // Индекс есть ровно у цветных стран, целый, 0–100.
  for (const bad of [{ ...good, x: undefined }, { c: "n", x: 50, i: { cpi: IND } }, { ...good, x: 101 }, { ...good, x: -1 },
    { ...good, x: 50.5 }, { ...good, x: "50" }, { ...good, xl: 200 }, { ...good, xm: NaN }, { ...good, xm: null }]) {
    assert.equal(validCountry("USA", bad), null, JSON.stringify(bad));
  }
  for (const ph of PHASES) assert.deepEqual(validCountry("USA", { ...good, ph }), { ...good, ph });
  for (const ph of ["x", 1, null, ""]) assert.equal(validCountry("USA", { ...good, ph }), null, String(ph));
  for (const [code, bad] of [["XXX", good], ["constructor", good], ["USA", { ...good, c: "x" }], ["USA", { ...good, c: 1 }],
    ["USA", { c: "g", x: 71 }], ["USA", { c: "g", x: 71, i: [] }], ["USA", { c: "g", x: 71, i: {} }], ["USA", { c: "g", x: 71, i: { zzz: IND } }],
    ["USA", { c: "g", x: 71, i: { cpi: { ...IND, v: NaN } } }], ["USA", { c: "g", x: 71, i: { cpi: IND, une: { ...IND, d: 5 } } }], ["USA", null],
    ["USA", { c: "g", x: 71, i: { toString: IND } }]] as const) {
    assert.equal(validCountry(code, bad), null, `${code} ${JSON.stringify(bad)}`);
  }
  // Плохая страна выпадает, остальные остаются.
  const r = validMacro({ ok: true, at: REAL.at, countries: { USA: good, XXX: good, DEU: { c: "q", i: {} }, JPN: { ...good, x: 7.5 } } });
  assert.deepEqual(Object.keys(r!.countries), ["USA"]);
});

test("списки: показатели, цвета, страны", () => {
  assert.deepEqual(INDS.map(([k]) => k), ["cpi", "une", "gdp", "ip", "cli"]);
  assert.deepEqual(INDS.map(([, p]) => p), [true, true, true, true, false]);
  assert.deepEqual([...COLORS], ["g", "y", "r", "n"]);
  assert.deepEqual([...SOURCES], ["oecd", "estat", "wb", "ilo"]);
  // Все страны ISO 3166-1 и Косово (XK — как у Евростата и Всемирного банка).
  assert.equal(Object.keys(ISO2).length, 250);
  assert.equal(ISO2["XKK"], undefined); // Косово — один код
  assert.deepEqual([ISO2["USA"], ISO2["XKX"], ISO2["COD"], ISO2["GBR"]], ["US", "XK", "CD", "GB"]);
  assert.ok(Object.isFrozen(ISO2));
  assert.ok(Object.values(ISO2).every((v) => /^[A-Z]{2}$/.test(v)));
});

test("проекция и обратно: центр, край, задняя сторона", () => {
  const c = project(10, 20, 10, 20);
  near(c.x, 0);
  near(c.y, 0);
  assert.equal(c.front, true);
  const back = project(-170, -20, 10, 20);
  assert.equal(back.front, false);
  const east = project(100, 0, 10, 0);
  near(east.x, 1);
  near(east.y, 0);
  assert.equal(east.front, true);
  const north = project(0, 90, 0, 0);
  near(north.y, 1);
  for (const [lon, lat, l0, t0] of [[30, 40, 10, 20], [-120, 35, -100, 20], [140, -30, 120, -10], [5, 60, 10, 51]]) {
    const p = project(lon!, lat!, l0!, t0!);
    const back2 = invert(p.x, p.y, l0!, t0!)!;
    near(back2[0], lon!, 1e-6);
    near(back2[1], lat!, 1e-6);
  }
  assert.deepEqual(invert(0, 0, 33, 44), [33, 44]);
  assert.equal(invert(0.8, 0.8, 0, 0), null);
  assert.deepEqual([wrap(190), wrap(-190), wrap(180), wrap(-180), wrap(540), wrap(10)], [-170, 170, -180, -180, -180, 10]);
});

test("контур на экране: задние точки — по краю дугой, целиком сзади — нет", () => {
  // Квадрат у центра — весь спереди, точки как есть.
  const sq = [0, 0, 100, 0, 100, 100, 0, 100];
  const p = ringPath(sq, 5, 5)!;
  assert.equal(p.length, 4);
  assert.ok(p.every(([x, y]) => Math.hypot(x, y) < 1));
  assert.equal(ringPath(sq, 180, 0), null);
  // Контур через край: задние точки на окружности, между ними — дуга.
  const wide = [-1200, 0, 0, 100, 1200, 0, 1700, 0, 1750, 500, -1700, 0];
  const w = ringPath(wide, 0, 0)!;
  assert.ok(w.length > wide.length / 2);
  const onEdge = w.filter(([x, y]) => Math.abs(Math.hypot(x, y) - 1) < 1e-9);
  assert.ok(onEdge.length >= 4);
  // Первая точка сзади — замыкание тоже дугой.
  const w2 = ringPath([1700, 0, 0, 0, 0, 100, -1700, 100], 0, 0)!;
  assert.ok(w2.length > 4);
  assert.deepEqual(limbArc(0, 0), []);
  const arc = limbArc(0, 1);
  assert.equal(arc.length, 12);
  assert.ok(arc.every(([x, y]) => Math.abs(Math.hypot(x, y) - 1) < 1e-12));
  // Коротким путём через ±π.
  const across = limbArc(3, -3);
  assert.ok(across.length > 0 && across.length < 10);
  assert.ok(across.every(([x]) => x < -0.9));
  assert.ok(limbArc(-3, 3).every(([x]) => x < -0.9));
});

test("попадание в страну, центр страны, контуры", () => {
  const sq = [0, 0, 100, 0, 100, 100, 0, 100];
  assert.equal(inRing(5, 5, sq), true);
  assert.equal(inRing(15, 5, sq), false);
  assert.equal(inRing(5, -1, sq), false);
  const shapes = validShapes(GLOBE);
  assert.ok(shapes.length > 150);
  assert.equal(hit(shapes, 10.4, 51.1), "DEU");
  assert.equal(hit(shapes, -100, 40), "USA");
  assert.equal(hit(shapes, 139.7, 35.7), "JPN");
  assert.equal(hit(shapes, 25, 0), "COD");   // ДР Конго — у контуров теперь коды всех стран
  assert.equal(hit(shapes, -30, 0), "");     // океан
  const [lon, lat] = center(shapes.find((s) => s.id === "DEU")!);
  assert.ok(lon > 6 && lon < 15 && lat > 47 && lat < 55, `${lon} ${lat}`);
  assert.deepEqual(center({ id: "", r: [] }), [0, 0]);
  // Центр — по самому длинному контуру (остров рядом не сдвигает его).
  assert.deepEqual(center({ id: "", r: [[0, 0, 100, 0, 100, 100, 0, 100], [500, 500, 510, 500]] }), [5, 5]);
  assert.deepEqual(center({ id: "", r: [[500, 500, 510, 500], [0, 0, 100, 0, 100, 100, 0, 100]] }), [5, 5]);
  for (const bad of [null, [], { v: 2, c: [] }, { v: 1, c: "x" }, { v: 1 }]) assert.deepEqual(validShapes(bad), []);
  assert.deepEqual(validShapes({ v: 1, c: [{ id: "A", r: [[1, 2, 3]] }, { id: 5, r: [] }, { id: "B", r: [[1.5, 2]] },
    { id: "C", r: [[1, 2]] }, { id: "D", r: "x" }, { id: "E", r: ["x"] }] }), [{ id: "C", r: [[1, 2]] }]);
});

test("приближение: щипок, колесо, пределы; перетаскивание за пальцем", () => {
  assert.deepEqual([clampZoom(0.5), clampZoom(3), clampZoom(99), clampZoom(NaN), clampZoom(Infinity)], [1, 3, 8, 1, 1]);
  assert.deepEqual([ZOOM_MIN, ZOOM_MAX], [1, 8]);
  assert.ok(LABEL_ZOOM > ZOOM_MIN && LABEL_ZOOM < ZOOM_MAX);
  assert.equal(pinch(1, 100, 200), 2);   // пальцы разошлись вдвое — вдвое крупнее
  assert.equal(pinch(4, 200, 100), 2);
  assert.equal(pinch(2, 0, 100), 2);     // щипок без начального расстояния — без изменений
  assert.equal(pinch(6, 100, 1000), 8);  // не крупнее предела
  assert.ok(wheel(2, -100) > 2 && wheel(2, 100) < 2);
  assert.equal(wheel(1, 1000), 1);
  near(wheel(2, 0), 2);
  // Палец вправо на четверть окружности — центр на 90°/π·2… западнее; вниз — севернее.
  const R = 100;
  const [lon, lat] = dragView(0, 0, (Math.PI / 2) * R, 0, R);
  near(lon, -90);
  near(lat, 0);
  near(dragView(0, 0, 0, (Math.PI / 4) * R, R)[1], 45);
  assert.equal(dragView(0, 70, 0, 100 * R, R)[1], 80);
  assert.equal(dragView(0, -70, 0, -100 * R, R)[1], -80);
  near(dragView(170, 0, -(Math.PI / 9) * R, 0, R)[0], -170);
});

test("почему такой цвет: что улучшается и что ухудшается — по порядку карточки", () => {
  const c = { c: "y" as const, i: { cpi: { ...IND, d: -1 as const }, une: { ...IND, d: 1 as const }, gdp: { ...IND, d: 0 as const },
    cli: { ...IND, d: 1 as const } } };
  assert.deepEqual(whyOf(c), { up: ["une", "cli"], dn: ["cpi"] });
  assert.deepEqual(whyOf({ c: "n", i: {} }), { up: [], dn: [] });
});

test("место среди стран: доля стран с меньшим значением; мало стран — не сравниваем", () => {
  const mk = (v: number): MacroCountry => ({ c: "y", i: { cpi: { ...IND, v } } });
  const reply: MacroReply = { ok: true, at: REAL.at, countries: { USA: mk(3), DEU: mk(2), JPN: mk(1), FRA: mk(4), ITA: mk(5) } };
  assert.equal(rankOf(reply, "USA", "cpi"), 50);   // ниже у двух из четырёх
  assert.equal(rankOf(reply, "ITA", "cpi"), 100);
  assert.equal(rankOf(reply, "JPN", "cpi"), 0);
  assert.equal(rankOf(reply, "USA", "une"), null); // показателя нет
  assert.equal(rankOf(reply, "XXX", "cpi"), null);
  const few = { ...reply, countries: { USA: mk(3), DEU: mk(2), JPN: mk(1), FRA: mk(4) } };
  assert.equal(RANK_MIN, 5);
  assert.equal(rankOf(few, "USA", "cpi"), null);
  // Округление — до целого процента.
  const six = { ...reply, countries: { ...reply.countries, KOR: mk(0) } };
  assert.equal(rankOf(six, "USA", "cpi"), 60);
  const seven = { ...six, countries: { ...six.countries, CHN: mk(9) } };
  assert.equal(rankOf(seven, "USA", "cpi"), 50);
  const eight = { ...seven, countries: { ...seven.countries, IND: mk(-1) } };
  assert.equal(rankOf(eight, "USA", "cpi"), 57); // 4 из 7
  // Равное значение — не «ниже»: выше, чем у тех, у кого строго меньше.
  const tie = { ...reply, countries: { ...reply.countries, KOR: mk(3) } };
  assert.equal(rankOf(tie, "USA", "cpi"), 40); // ниже — у двух из пяти, KOR — наравне
  // Другой источник — другие правила подсчёта: не сравниваем (ревизия 31.12.2026).
  const wb = (v: number): MacroCountry => ({ c: "y", i: { cpi: { ...IND, v, s: "wb" } } });
  const mixed = { ...reply, countries: { ...reply.countries, KEN: wb(-5), NGA: wb(-6), EGY: wb(-7) } };
  assert.equal(rankOf(mixed, "USA", "cpi"), 50);   // три страны банка — мимо
  assert.equal(rankOf(mixed, "KEN", "cpi"), null); // своих — три, меньше RANK_MIN
});

test("поиск страны словами: без регистра и ударений, коды, привычные названия, порядок совпадений", () => {
  assert.equal(foldName("  Кот-д’Ивуар "), "кот д ивуар");
  assert.equal(foldName("CÔTE  d'Ivoire"), "cote d ivoire");
  assert.equal(foldName("Ёлка—Türkiye"), "елка turkiye");
  assert.equal(foldName("—…"), "");
  const ru = { DEU: "Германия", AUT: "Австрия", AUS: "Австралия", ARG: "Аргентина", ARM: "Армения", ABW: "Аруба",
    COD: "Конго - Киншаса", COG: "Конго - Браззавиль", USA: "Соединенные Штаты", ZZZ: "Германия Z", XKX: "Косово" };
  const short = { USA: "США" };
  const en = { DEU: "Germany", NLD: "Netherlands", CIV: "Côte d’Ivoire", GBR: "United Kingdom" };
  const lists = [ru, short, en];
  // Точно, без регистра; ZZZ — не наш код, его нет.
  assert.equal(findCountry("германия", lists), "DEU");
  assert.equal(findCountry("  ГЕРМАНИЯ ", lists), "DEU");
  assert.equal(findCountry("сша", lists), "USA");
  assert.equal(findCountry("germany", lists), "DEU");
  // Коды ISO: три буквы и две.
  assert.equal(findCountry("deu", []), "DEU");
  assert.equal(findCountry("De", []), "DEU");
  // Начало названия: короче — раньше (Австрия), а страна с данными — раньше всех.
  assert.equal(findCountry("авст", lists), "AUT");
  assert.equal(findCountry("авст", lists, new Set(["AUS"])), "AUS");
  assert.equal(findCountry("ар", lists), "ABW");
  assert.equal(findCountry("ар", lists, new Set(["ARG", "ARM"])), "ARM");
  // Точное — лучше всех, даже страны с данными: «Нигер» — не Нигерия.
  assert.equal(findCountry("нигер", [{ NER: "Нигер", NGA: "Нигерия" }], new Set(["NGA"])), "NER");
  // Начало названия — лучше начала второго слова, даже если то название короче.
  assert.equal(findCountry("кон", [{ COD: "Конго длинное название", USA: "Штаты Кон" }]), "COD");
  // Чужие коды и не строки — не страны.
  assert.equal(findCountry("атлант", [{ ZZZ: "Атлантида" }]), null);
  assert.equal(findCountry("5", [{ DEU: 5 as unknown as string }]), null);
  // Совсем равные (то же совпадение, та же длина) — первая по списку: язык человека раньше английского.
  assert.equal(findCountry("конго", [{ COD: "Конго" }, { COG: "Конго" }]), "COD");
  assert.equal(findCountry("конго", [{ COG: "Конго" }, { COD: "Конго" }]), "COG");
  // Начало слова внутри: «киншаса», «штаты»; кусок внутри — от двух знаков.
  assert.equal(findCountry("киншаса", lists), "COD");
  assert.equal(findCountry("штат", lists), "USA");
  assert.equal(findCountry("ерман", lists), "DEU");
  assert.equal(findCountry("е", [{ DEU: "Германия" }]), null);
  // Начало названия — лучше начала слова, начало слова — лучше куска.
  assert.equal(findCountry("кон", [{ USA: "Штаты Кон", COD: "Конго" }]), "COD");
  assert.equal(findCountry("рм", [{ DEU: "Германия", ARM: "Армения рм" }]), "ARM");
  assert.equal(findCountry("рм", [{ DEU: "Германия рм", ARM: "Армения" }]), "DEU");
  // Привычные названия: Англия, Голландия, Белоруссия; ударения не мешают.
  assert.equal(findCountry("англия", []), "GBR");
  assert.equal(findCountry("Голландия", []), "NLD");
  assert.equal(findCountry("holland", []), "NLD");
  assert.equal(findCountry("Ivory", []), "CIV");
  assert.equal(findCountry("cote", lists), "CIV");
  assert.ok(ALIASES.every(([c]) => c in ISO2));
  // Пусто, мусор, чужое — ничего.
  for (const q of ["", "   ", "—", "Атлантида", "x"]) assert.equal(findCountry(q, lists), null, q);
  assert.equal(findCountry("Германия", [{ DEU: 5 as unknown as string, AUT: "" }]), null);
});

test("приближение к найденной стране: маленькая — крупно, большая — не меньше FIT_MIN", () => {
  // Точка — радиус 0: до предела.
  assert.equal(fitZoom({ id: "LUX", r: [[60, 495, 60, 495]] }), ZOOM_MAX);
  // Квадрат ±1° у экватора: радиус ≈1.41° — до предела (0.45 / sin 1.41° ≈ 18).
  assert.equal(fitZoom({ id: "X", r: [[-10, -10, 10, -10, 10, 10, -10, 10]] }), ZOOM_MAX);
  // ±10°: радиус ≈14.1° → 0.45 / sin(14.1°) ≈ 1.85.
  const k = fitZoom({ id: "X", r: [[-100, -100, 100, -100, 100, 100, -100, 100]] });
  const r = Math.acos(Math.cos(10 * Math.PI / 180) ** 2);
  near(k, FIT_SHARE / Math.sin(r), 1e-9);
  // Огромная — FIT_MIN; берётся самый длинный контур, а не все.
  assert.equal(fitZoom({ id: "X", r: [[-800, -400, 800, -400, 800, 400, -800, 400], [0, 0, 1, 1]] }), FIT_MIN);
  assert.equal(fitZoom({ id: "X", r: [[0, 0, 1, 1], [-800, -400, 800, -400, 800, 400, -800, 400]] }), FIT_MIN);
  // Пустой — без падения.
  assert.equal(fitZoom({ id: "X", r: [] }), ZOOM_MAX);
});

test("поворот к цели: доходит и по долготе, и по широте; коротким путём; широта — до ±80°", () => {
  // «Весь глобус»: та же долгота, другая широта — раньше поворот обрывался в первом же кадре.
  let v = { lon: 10, lat: 51, done: false };
  let frames = 0;
  while (!v.done && frames < 500) { v = turnStep(v.lon, v.lat, [10, 20], 0.1); frames++; }
  assert.ok(v.done && frames > 10, String(frames));
  assert.ok(Math.abs(v.lat - 20) < TURN_DONE && Math.abs(v.lon - 10) < TURN_DONE, JSON.stringify(v));
  // Первый кадр — не готово, хотя долгота уже совпадает.
  assert.equal(turnStep(10, 51, [10, 20], 0.1).done, false);
  // Страна чуть западнее, но далеко на юге: долгота сойдётся раньше — ждём широту.
  v = { lon: 10, lat: 51, done: false };
  while (!v.done) v = turnStep(v.lon, v.lat, [8, -9], 0.15);
  assert.ok(Math.abs(v.lat + 9) < TURN_DONE, String(v.lat));
  // Сразу (меньше движения): ровно в цели.
  assert.deepEqual(turnStep(10, 51, [-64, -17], 1), { lon: -64, lat: -17, done: true });
  // Через линию перемены дат — коротким путём, а не через весь глобус.
  const step = turnStep(170, 0, [-170, 0], 0.5);
  assert.ok(Math.abs(Math.abs(step.lon) - 180) < 1e-9, String(step.lon));
  // Широта цели за ±80° — до ±80°, и поворот заканчивается.
  v = { lon: 0, lat: 0, done: false };
  frames = 0;
  while (!v.done && frames < 500) { v = turnStep(v.lon, v.lat, [0, 89], 0.2); frames++; }
  assert.ok(v.done && Math.abs(v.lat - 80) < TURN_DONE, String(v.lat));
  assert.equal(turnStep(0, 79.95, [0, 89], 0).done, true);
  assert.equal(turnStep(0.25, 0, [0, 0], 0).done, false);
  assert.equal(turnStep(0, 0.25, [0, 0], 0).done, false);
});
