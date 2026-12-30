/**
 * Макро-глобус: проверка ответа /api/macro и математика глобуса — чистые
 * функции (их тестирует node --test без браузера).
 *
 * Договор с сервером — wt_macro.py: {"ok": true, "at": когда данные получены,
 * "countries": {ISO3: {"c": цвет, "x"/"xl"/"xm": индекс и его половины,
 * "ph": фаза, "i": {показатель: {v, p, at, pat, d, m, l, n, s}}}}}.
 * Модель, индекс, цвет и фазу считает сервер (правило владельца 30.12.2026
 * «своя модель»: уровень относительно нормы страны и движение против её
 * обычных колебаний, три блока — рост, занятость, цены; индекс от 60 —
 * зелёный, до 40 — красный, между — жёлтый, меньше двух блоков — серый;
 * фаза — «часы делового цикла» ОЭСР). Здесь — то, что видит человек: что
 * улучшается и что ухудшается (whyOf), лучше или хуже нормы показатель
 * (levelOf) и где страна среди остальных (rankOf) — подсказкой, а не
 * цветом. Страна не того вида отбрасывается целиком, ответ не того вида —
 * null («нет данных»), а не падение экрана.
 *
 * Глобус — ортографическая проекция без библиотек: точка (долгота, широта)
 * поворачивается так, что в центре — (lon0, lat0); видна передняя половина,
 * задние точки контура прижимаются к краю круга (так обрезается страна на
 * краю глобуса). Касание переводится обратно в долготу и широту, страна
 * под пальцем — по попаданию в её контур.
 */
import type { MacroCountry, MacroInd, MacroReply } from "./types";

export type MacroColor = MacroCountry["c"];
export type IndKey = "cpi" | "une" | "gdp" | "ip" | "cli";

/** Показатели в порядке карточки страны; true — в процентах. */
export const INDS: readonly (readonly [IndKey, boolean])[] = [
  ["cpi", true], ["une", true], ["gdp", true], ["ip", true], ["cli", false],
];
export const COLORS: readonly MacroColor[] = ["g", "y", "r", "n"];
export type MacroPhase = NonNullable<MacroCountry["ph"]>;
export const PHASES: readonly MacroPhase[] = ["up", "slow", "down", "rec"];
/** Меньше этого стран с показателем — места среди стран не показываем. */
export const RANK_MIN = 5;
export type MacroSrc = MacroInd["s"];
export const SOURCES: readonly MacroSrc[] = ["oecd", "estat", "wb", "ilo"];
/** Оценка уровня от этого — «лучше нормы», до минус этого — «хуже нормы»
 *  (как MOVE_SIGN сервера для движения: половина обычного разброса). */
export const LEVEL_SIGN = 0.25;

/** Страны глобуса: ISO 3166-1 alpha-3 (как у сервера и в контурах) → alpha-2
 *  (по нему браузер называет страну на языке человека — Intl.DisplayNames). */
// ISO — сгенерировано tools/build-globe.py, руками не править
const ISO_PAIRS =
  "ABWAW AFGAF AGOAO AIAAI ALAAX ALBAL ANDAD AREAE ARGAR ARMAM ASMAS ATAAQ ATFTF ATGAG AUSAU AUTAT " +
  "AZEAZ BDIBI BELBE BENBJ BESBQ BFABF BGDBD BGRBG BHRBH BHSBS BIHBA BLMBL BLRBY BLZBZ BMUBM BOLBO " +
  "BRABR BRBBB BRNBN BTNBT BVTBV BWABW CAFCF CANCA CCKCC CHECH CHLCL CHNCN CIVCI CMRCM CODCD COGCG " +
  "COKCK COLCO COMKM CPVCV CRICR CUBCU CUWCW CXRCX CYMKY CYPCY CZECZ DEUDE DJIDJ DMADM DNKDK DOMDO " +
  "DZADZ ECUEC EGYEG ERIER ESHEH ESPES ESTEE ETHET FINFI FJIFJ FLKFK FRAFR FROFO FSMFM GABGA GBRGB " +
  "GEOGE GGYGG GHAGH GIBGI GINGN GLPGP GMBGM GNBGW GNQGQ GRCGR GRDGD GRLGL GTMGT GUFGF GUMGU GUYGY " +
  "HKGHK HMDHM HNDHN HRVHR HTIHT HUNHU IDNID IMNIM INDIN IOTIO IRLIE IRNIR IRQIQ ISLIS ISRIL ITAIT " +
  "JAMJM JEYJE JORJO JPNJP KAZKZ KENKE KGZKG KHMKH KIRKI KNAKN KORKR KWTKW LAOLA LBNLB LBRLR LBYLY " +
  "LCALC LIELI LKALK LSOLS LTULT LUXLU LVALV MACMO MAFMF MARMA MCOMC MDAMD MDGMG MDVMV MEXMX MHLMH " +
  "MKDMK MLIML MLTMT MMRMM MNEME MNGMN MNPMP MOZMZ MRTMR MSRMS MTQMQ MUSMU MWIMW MYSMY MYTYT NAMNA " +
  "NCLNC NERNE NFKNF NGANG NICNI NIUNU NLDNL NORNO NPLNP NRUNR NZLNZ OMNOM PAKPK PANPA PCNPN PERPE " +
  "PHLPH PLWPW PNGPG POLPL PRIPR PRKKP PRTPT PRYPY PSEPS PYFPF QATQA REURE ROURO RUSRU RWARW SAUSA " +
  "SDNSD SENSN SGPSG SGSGS SHNSH SJMSJ SLBSB SLESL SLVSV SMRSM SOMSO SPMPM SRBRS SSDSS STPST SURSR " +
  "SVKSK SVNSI SWESE SWZSZ SXMSX SYCSC SYRSY TCATC TCDTD TGOTG THATH TJKTJ TKLTK TKMTM TLSTL TONTO " +
  "TTOTT TUNTN TURTR TUVTV TWNTW TZATZ UGAUG UKRUA UMIUM URYUY USAUS UZBUZ VATVA VCTVC VENVE VGBVG " +
  "VIRVI VNMVN VUTVU WLFWF WSMWS XKXXK YEMYE ZAFZA ZMBZM ZWEZW ";
// конец ISO
export const ISO2: Readonly<Record<string, string>> = Object.freeze(
  Object.fromEntries(ISO_PAIRS.trim().split(" ").map((p) => [p.slice(0, 3), p.slice(3)])),
);

const T_MIN = 1_600_000_000;
const T_MAX = 2_200_000_000;
const PERIOD = /^\d{4}-(0[1-9]|1[0-2]|Q[1-4])$/;
const VAL_MAX = 1000;

type Raw = Record<string, unknown>;
const isObj = (v: unknown): v is Raw => typeof v === "object" && v !== null && !Array.isArray(v);
const own = (o: object, k: string): boolean => Object.prototype.hasOwnProperty.call(o, k);
// NaN и бесконечность не проходят сравнение с пределом — отдельная проверка не нужна.
const isVal = (v: unknown): v is number => typeof v === "number" && Math.abs(v) <= VAL_MAX;
const isScore = (v: unknown): v is number => typeof v === "number" && Math.abs(v) <= 1;
const isIdx = (v: unknown): v is number => Number.isInteger(v) && (v as number) >= 0 && (v as number) <= 100;

/** Один показатель: того вида — копия известных полей, иначе null. */
export function validInd(r: unknown): MacroInd | null {
  if (!isObj(r) || !isVal(r["v"]) || !isVal(r["p"])) return null;
  const at = r["at"];
  const pat = r["pat"];
  const d = r["d"];
  if (typeof at !== "string" || !PERIOD.test(at) || typeof pat !== "string" || !PERIOD.test(pat) || pat >= at) return null;
  if (d !== -1 && d !== 0 && d !== 1) return null;
  const m = r["m"];
  const s = r["s"];
  if (!isScore(m) || typeof s !== "string" || !(SOURCES as readonly string[]).includes(s)) return null;
  const out: MacroInd = { v: r["v"], p: r["p"], at, pat, d, m, s: s as MacroSrc };
  const l = r["l"];
  const n = r["n"];
  // Уровень и норма — только вместе.
  if (l === undefined && n === undefined) return out;
  if (!isScore(l) || !isVal(n)) return null;
  return { ...out, l, n };
}

/** Одна страна: известный код, цвет из четырёх, показатели — только
 *  известные и того вида. Хоть что-то не так — страны нет. */
export function validCountry(code: string, r: unknown): MacroCountry | null {
  if (!own(ISO2, code) || !isObj(r) || typeof r["c"] !== "string" || !(COLORS as readonly string[]).includes(r["c"])) return null;
  const raw = r["i"];
  if (!isObj(raw)) return null;
  const i: MacroCountry["i"] = {};
  for (const k of Object.keys(raw)) {
    const key = INDS.find(([n]) => n === k)?.[0];
    const ind = key ? validInd(raw[k]) : null;
    if (!key || !ind) return null;
    i[key] = ind;
  }
  if (!Object.keys(i).length) return null;
  const out: MacroCountry = { c: r["c"] as MacroColor, i };
  // Индекс есть ровно тогда, когда есть цвет: серой стране его не считали.
  if ((r["x"] === undefined) !== (out.c === "n")) return null;
  for (const k of ["x", "xl", "xm"] as const) {
    const x = r[k];
    if (x === undefined) continue;
    if (!isIdx(x)) return null;
    out[k] = x;
  }
  const ph = r["ph"];
  if (ph !== undefined) {
    if (typeof ph !== "string" || !(PHASES as readonly string[]).includes(ph)) return null;
    out.ph = ph as MacroPhase;
  }
  return out;
}

/** Ответ /api/macro: того вида — с годными странами, иначе null. */
export function validMacro(raw: unknown): MacroReply | null {
  if (!isObj(raw) || raw["ok"] !== true || typeof raw["at"] !== "number" || !Number.isInteger(raw["at"])
    || raw["at"] < T_MIN || raw["at"] > T_MAX || !isObj(raw["countries"])) return null;
  const countries: Record<string, MacroCountry> = {};
  for (const [code, r] of Object.entries(raw["countries"])) {
    const c = validCountry(code, r);
    if (c) countries[code] = c;
  }
  return { ok: true, at: raw["at"], countries };
}

/** Почему такой цвет: какие показатели улучшаются и какие ухудшаются — в
 *  порядке карточки. «Без изменений» — ни туда, ни сюда. */
export function whyOf(c: MacroCountry): { up: IndKey[]; dn: IndKey[] } {
  const up: IndKey[] = [];
  const dn: IndKey[] = [];
  for (const [k] of INDS) {
    const d = c.i[k]?.d;
    if (d === 1) up.push(k);
    else if (d === -1) dn.push(k);
  }
  return { up, dn };
}

/** Уровень показателя относительно нормы страны: +1 — лучше, -1 — хуже,
 *  0 — около нормы; нормы нет — null. */
export function levelOf(ind: MacroInd): -1 | 0 | 1 | null {
  if (ind.l === undefined) return null;
  if (ind.l >= LEVEL_SIGN) return 1;
  if (ind.l <= -LEVEL_SIGN) return -1;
  return 0;
}

/** Место страны среди остальных по показателю: у какой доли других стран
 *  значение ниже (0–100 %). Сравниваются только страны с тем же источником
 *  (ревизия 31.12.2026): безработица Всемирного банка — по национальным
 *  правилам (часто зарегистрированная), у ОЭСР и Евростата — по МОТ; у
 *  Дании это 3 % против 6,6 %. Стран меньше RANK_MIN — null: сравнивать не
 *  с чем. Это подсказка, а не оценка: у стран разная норма. */
export function rankOf(reply: MacroReply, code: string, k: IndKey): number | null {
  const mine = reply.countries[code]?.i[k];
  if (!mine) return null;
  const others = Object.entries(reply.countries).filter(([c, x]) => c !== code && x.i[k]?.s === mine.s).map(([, x]) => x.i[k]!.v);
  if (others.length + 1 < RANK_MIN) return null;
  return Math.round((100 * others.filter((v) => v < mine.v).length) / others.length);
}

/** Сколько стран каждого цвета (легенда). */
export function tally(reply: MacroReply): Record<MacroColor, number> {
  const out: Record<MacroColor, number> = { g: 0, y: 0, r: 0, n: 0 };
  for (const c of Object.values(reply.countries)) out[c.c] += 1;
  return out;
}

// ── глобус ─────────────────────────────────────────────────────────────

const RAD = Math.PI / 180;

/** Точка на экране: x, y в долях радиуса (центр — 0, край — 1, y вверх) и
 *  видна ли (на передней половине). */
export interface Pt { x: number; y: number; front: boolean }

/** Ортографическая проекция с центром (lon0, lat0). */
export function project(lon: number, lat: number, lon0: number, lat0: number): Pt {
  const l = (lon - lon0) * RAD;
  const p = lat * RAD;
  const p0 = lat0 * RAD;
  const x = Math.cos(p) * Math.sin(l);
  const y = Math.cos(p0) * Math.sin(p) - Math.sin(p0) * Math.cos(p) * Math.cos(l);
  const z = Math.sin(p0) * Math.sin(p) + Math.cos(p0) * Math.cos(p) * Math.cos(l);
  return { x, y, front: z >= 0 };
}

/** Обратно: точка круга (доли радиуса) → [долгота, широта]; вне круга — null. */
export function invert(x: number, y: number, lon0: number, lat0: number): [number, number] | null {
  const rho = Math.hypot(x, y);
  if (rho > 1) return null;
  if (rho === 0) return [lon0, lat0];
  const c = Math.asin(rho);
  const p0 = lat0 * RAD;
  const lat = Math.asin(Math.cos(c) * Math.sin(p0) + (y * Math.sin(c) * Math.cos(p0)) / rho) / RAD;
  const lon = lon0 + Math.atan2(x * Math.sin(c), rho * Math.cos(c) * Math.cos(p0) - y * Math.sin(c) * Math.sin(p0)) / RAD;
  return [wrap(lon), lat];
}

/** Долгота в [-180, 180). */
export const wrap = (lon: number): number => ((((lon + 180) % 360) + 360) % 360) - 180;

/** Шаг дуги по краю круга, радиан. */
const ARC_STEP = 0.08;

/** Точки дуги края круга от угла a0 к a1 (коротким путём), без самих концов. */
export function limbArc(a0: number, a1: number): [number, number][] {
  let d = a1 - a0;
  if (d > Math.PI) d -= 2 * Math.PI;
  if (d < -Math.PI) d += 2 * Math.PI;
  const n = Math.floor(Math.abs(d) / ARC_STEP);
  const out: [number, number][] = [];
  for (let k = 1; k <= n; k++) {
    const a = a0 + (d * k) / (n + 1);
    out.push([Math.cos(a), Math.sin(a)]);
  }
  return out;
}

/** Контур на экране: точки в долях радиуса. Задние точки прижаты к краю
 *  круга, а между двумя задними подряд контур идёт по самому краю (дугой,
 *  не хордой) — иначе у страны на краю глобуса видна цветная полоска.
 *  Контур целиком сзади — null (его не рисуем). ring — [x0, y0, x1, y1, …]
 *  в десятых долях градуса (src/assets/globe.json). */
export function ringPath(ring: readonly number[], lon0: number, lat0: number): [number, number][] | null {
  const out: [number, number][] = [];
  let seen = false;
  let back: number | null = null; // угол предыдущей задней точки
  let first: number | null = null; // угол первой точки, если она задняя
  for (let k = 0; k + 1 < ring.length; k += 2) {
    const p = project(ring[k]! / 10, ring[k + 1]! / 10, lon0, lat0);
    if (p.front) {
      seen = true;
      out.push([p.x, p.y]);
      back = null;
      continue;
    }
    const a = Math.atan2(p.y, p.x);
    if (k === 0) first = a;
    if (back !== null) out.push(...limbArc(back, a));
    out.push([Math.cos(a), Math.sin(a)]);
    back = a;
  }
  if (!seen) return null;
  // Замыкание: последняя и первая точки обе сзади — тоже дугой.
  if (back !== null && first !== null) out.push(...limbArc(back, first));
  return out;
}

/** Лежит ли (lon, lat) внутри контура (луч по долготе; контуры стран —
 *  в пределах ±180°). */
export function inRing(lon: number, lat: number, ring: readonly number[]): boolean {
  let inside = false;
  const n = ring.length;
  for (let a = 0, b = n - 2; a + 1 < n; b = a, a += 2) {
    const xa = ring[a]! / 10;
    const ya = ring[a + 1]! / 10;
    const xb = ring[b]! / 10;
    const yb = ring[b + 1]! / 10;
    if (ya > lat !== yb > lat && lon < ((xb - xa) * (lat - ya)) / (yb - ya) + xa) inside = !inside;
  }
  return inside;
}

/** Контуры для глобуса: страна (код или "") и её кольца. */
export interface Shape { id: string; r: number[][] }

/** Страна под точкой (lon, lat): первая, в чей контур попали; нет — "". */
export function hit(shapes: readonly Shape[], lon: number, lat: number): string {
  return shapes.find((s) => s.r.some((ring) => inRing(lon, lat, ring)))?.id ?? "";
}

/** Самый длинный контур страны (материк, а не острова). */
const longest = (shape: Shape): number[] => shape.r.reduce((a, b) => (b.length > a.length ? b : a), [] as number[]);

/** Центр страны для поворота глобуса к ней: середина самого длинного контура. */
export function center(shape: Shape): [number, number] {
  const ring = longest(shape);
  let lon = 0;
  let lat = 0;
  const n = ring.length / 2;
  for (let k = 0; k + 1 < ring.length; k += 2) {
    lon += ring[k]! / 10;
    lat += ring[k + 1]! / 10;
  }
  return n ? [lon / n, lat / n] : [0, 0];
}

/** Масштаб, с которым найденная страна видна целиком и крупно: её радиус
 *  (от центра до дальней точки самого длинного контура, по сфере) — на
 *  FIT_SHARE радиуса круга; не меньше FIT_MIN (подписи видны и у больших
 *  стран), не больше ZOOM_MAX (маленькие). */
export const FIT_SHARE = 0.45;
export const FIT_MIN = 1.6;
export function fitZoom(shape: Shape): number {
  const [lon0, lat0] = center(shape);
  const ring = longest(shape);
  let far = 0;
  for (let k = 0; k + 1 < ring.length; k += 2) {
    const l = (ring[k]! / 10 - lon0) * RAD;
    const p = (ring[k + 1]! / 10) * RAD;
    const p0 = lat0 * RAD;
    const cos = Math.sin(p0) * Math.sin(p) + Math.cos(p0) * Math.cos(p) * Math.cos(l);
    far = Math.max(far, Math.acos(Math.max(-1, Math.min(1, cos))));
  }
  const r = Math.sin(Math.min(far, Math.PI / 2));
  return clampZoom(Math.max(FIT_MIN, r > 0 ? FIT_SHARE / r : ZOOM_MAX));
}

// ── поиск страны словами ───────────────────────────────────────────────

/** Название для сравнения: без регистра, ударений и знаков (ё = е, é = e,
 *  «Конго - Киншаса» = «конго киншаса»), пробелы — одиночные. */
export function foldName(s: string): string {
  return s.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase("en")
    .replace(/[\s\p{P}\p{S}]+/gu, " ").trim();
}

/** Привычные названия, которых нет в Intl.DisplayNames (старые и
 *  разговорные): ищутся наравне с остальными, на экран не выводятся. */
export const ALIASES: readonly (readonly [string, string])[] = Object.freeze([
  ["BLR", "Белоруссия"], ["GBR", "Англия"], ["GBR", "England"], ["NLD", "Голландия"], ["NLD", "Holland"],
  ["CIV", "Ivory Coast"], ["USA", "Америка"], ["USA", "America"], ["TUR", "Turkey"], ["CZE", "Czech Republic"],
  ["SWZ", "Swaziland"], ["SWZ", "Свазиленд"], ["COD", "DRC"], ["COD", "ДРК"], ["ARE", "UAE"],
] as const);

/** Страна по словам человека. names — списки «код → название» (язык
 *  человека, английский, короткие вроде «США», «UK»); код ISO тоже годится
 *  («DEU», «de»). Лучше всего — точное совпадение, потом начало названия,
 *  потом начало слова в нём, потом кусок внутри (от двух знаков). Равные —
 *  короче название, потом раньше по списку. Ничего — null. */
export function findCountry(query: string, names: readonly Readonly<Record<string, string>>[],
  known: ReadonlySet<string> = new Set()): string | null {
  const q = foldName(query);
  if (!q) return null;
  let found: string | null = null;
  let top = Infinity;
  let shortest = Infinity;
  // Равные по совпадению: сперва страна с данными (known), потом короче название.
  const consider = (code: string, rank: number, len: number) => {
    const r = rank * 2 + (known.has(code) ? 0 : 1);
    if (r < top || (r === top && len < shortest)) [found, top, shortest] = [code, r, len];
  };
  for (const code of Object.keys(ISO2)) {
    if (q === foldName(code) || q === foldName(ISO2[code]!)) consider(code, 0, 0);
  }
  for (const [code, name] of [...names.flatMap((list) => Object.entries(list)), ...ALIASES]) {
    const n = own(ISO2, code) && typeof name === "string" ? foldName(name) : "";
    if (!n) continue;
    if (n === q) consider(code, 0, n.length);
    else if (n.startsWith(q)) consider(code, 1, n.length);
    else if (n.split(" ").some((w) => w.startsWith(q))) consider(code, 2, n.length);
    else if (q.length >= 2 && n.includes(q)) consider(code, 3, n.length);
  }
  return found;
}

/** Контуры из src/assets/globe.json: того вида — список, иначе пусто. */
export function validShapes(raw: unknown): Shape[] {
  if (!isObj(raw) || raw["v"] !== 1 || !Array.isArray(raw["c"])) return [];
  return raw["c"].filter((s): s is Shape => isObj(s) && typeof s["id"] === "string" && Array.isArray(s["r"])
    && s["r"].every((ring) => Array.isArray(ring) && ring.length % 2 === 0 && ring.every((v) => Number.isInteger(v))));
}

// ── приближение и перетаскивание ───────────────────────────────────────

/** Масштаб глобуса: 1 — весь глобус в круге, ZOOM_MAX — страна во весь экран. */
export const ZOOM_MIN = 1;
export const ZOOM_MAX = 8;
/** С этого масштаба на глобусе подписаны страны с данными. */
export const LABEL_ZOOM = 2.5;
export const clampZoom = (k: number): number => (Number.isFinite(k) ? Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, k)) : ZOOM_MIN);

/** Щипок двумя пальцами: масштаб в начале k0, расстояние между пальцами
 *  было d0, стало d. */
export const pinch = (k0: number, d0: number, d: number): number => clampZoom(d0 > 0 ? (k0 * d) / d0 : k0);

/** Колесо мыши: вниз — отдалить, вверх — приблизить (плавно, как в картах). */
export const wheel = (k: number, deltaY: number): number => clampZoom(k * Math.exp(-deltaY * 0.0015));

/** Перетаскивание на (dx, dy) px при радиусе глобуса R px: точка под пальцем
 *  едет за пальцем. Широта центра — в пределах ±80°, долгота — по кругу. */
export function dragView(lon0: number, lat0: number, dx: number, dy: number, R: number): [number, number] {
  const deg = 180 / Math.PI / R;
  return [wrap(lon0 - dx * deg), Math.max(-80, Math.min(80, lat0 + dy * deg))];
}

/** Насколько близко к цели поворот считается законченным, градусов. */
export const TURN_DONE = 0.2;

/** Один кадр поворота к цели [долгота, широта]: доля f пути (1 — сразу),
 *  долгота — коротким путём, широта — не дальше ±80°. Готово, когда близко
 *  и по долготе, и по широте (ревизия 31.12.2026: раньше — только по
 *  долготе, и «весь глобус» или страна строго к северу недокручивались). */
export function turnStep(lon: number, lat: number, target: readonly [number, number], f: number): { lon: number; lat: number; done: boolean } {
  const dl = wrap(target[0] - lon);
  const dt = Math.max(-80, Math.min(80, target[1])) - lat;
  const nl = wrap(lon + dl * f);
  const nt = lat + dt * f;
  const done = Math.abs(wrap(target[0] - nl)) < TURN_DONE && Math.abs(Math.max(-80, Math.min(80, target[1])) - nt) < TURN_DONE;
  return { lon: nl, lat: nt, done };
}
