/**
 * Институциональные потоки — модуль приложения: тип ответа /api/etf, его
 * проверка и все расчёты экрана. Без React и без зависимостей: тесты
 * (node --test) гоняют его как есть.
 *
 * Ответ сервера проверяется целиком, до последней клетки: подменённый или
 * старый ответ (в том числе сохранённый в телефоне до обновления) не роняет
 * экран и не рисует чепуху — такой ответ просто не годится, и экран берёт
 * сохранённый или просит повторить. В память и на устройство идёт только
 * копия с известными полями.
 *
 * Деньги в ответе — тысячи долларов (день, фонд за день), монеты — BTC.
 */

/** Торговый день: [начало суток UTC, поток всех фондов $ тыс., монет, цена, [поток фонда $ тыс. | null]]. */
export type EtfDay = [number, number, number, number, (number | null)[]];

export interface EtfFund {
  /** Тикер. */
  t: string;
  /** Полное имя фонда (из его отчёта в SEC), может быть пустым. */
  n: string;
  /** Страна (ISO), пусто — неизвестна. */
  c?: string;
  /** Активы фонда, $. */
  aum: number;
  /** Запас фонда на сегодня, BTC. */
  hold?: number;
  /** Комиссия фонда, % в год; null — неизвестна. */
  fee: number | null;
  /** Поток с запуска, $ и BTC. */
  cum: number;
  cumc: number;
}

export interface EtfCoin {
  funds: EtfFund[];
  days: EtfDay[];
  /** Цена BTC сейчас. */
  px?: number;
  /** «Данные по» — дата набора (ГГГГ-ММ-ДД). */
  through?: string;
  /** Доля фондов от добытых монет, % — по сводке одного дня на сервере. Экран
   *  её не берёт: долю считает assets() от того же запаса, что показывает. */
  share: number | null;
  /** Активы всех фондов по дням (сводка TFTC, с мая 2025): [начало суток, $]. */
  tna?: [number, number][];
}

/** Держатель: [имя, FUND или COMPANY, страна ISO, тикер, BTC, дата отчёта unix (у фонда 0)]. */
export type BtcHolder = [string, "FUND" | "COMPANY", string, string, number, number];

export interface EtfReply {
  ok: boolean;
  error?: string;
  coins: { btc?: EtfCoin };
  /** Крупнейшие держатели по убыванию запаса. */
  holders?: BtcHolder[];
  /** Позиции на CME по отчёту CFTC, в монетах, по неделям: [дата, открытый интерес, 4 группы × (лонг, шорт)]. */
  cme?: { btc?: number[][] };
  at: number;
}

/** Ответ живёт столько же, сколько на сервере (wt_etf.TTL): фонды отчитываются раз в сутки. */
export const ETF_TTL_MS = 60 * 60_000;
/** Начало торгов спотовыми биткоин-ETF в США — 11 января 2024 г. */
export const ETF_LAUNCH = 1_704_931_200;

const DAY = 86_400;
/** Пределы правдоподобия: поток всех фондов за день — до $100 млрд (в $ тыс.), монет — до всех 21 млн. */
const USD_K_MAX = 1e8;
const BTC_MAX = 21_000_000;
const AUM_MAX = 1e13;
const PX_MAX = 1e8;
const FUNDS_MAX = 64;
const DAYS_MAX = 10_000;
const HOLDERS_MAX = 500;
const CME_MAX = 2_000;
const NAME_MAX = 120;
/** Активы всех фондов за день, $ — как на сервере (TNA_MIN…TNA_MAX). */
const TNA_MIN = 1e9;
const TNA_MAX = 1e13;
const TICKER = /^[A-Z0-9]{1,10}$/;
const COUNTRY = /^(?:[A-Z]{2})?$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const within = (v: unknown, lo: number, hi: number): v is number => isNum(v) && v >= lo && v <= hi;
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

function validFund(f: unknown): EtfFund | null {
  if (!isObj(f)) return null;
  const { t, n, c, aum, hold, fee, cum, cumc } = f;
  if (typeof t !== "string" || !TICKER.test(t) || typeof n !== "string" || n.length > NAME_MAX) return null;
  if (c !== undefined && (typeof c !== "string" || !COUNTRY.test(c))) return null;
  if (!within(aum, 0, AUM_MAX) || !within(cum, -AUM_MAX, AUM_MAX) || !within(cumc, -BTC_MAX, BTC_MAX)) return null;
  if (hold !== undefined && !within(hold, 0, BTC_MAX)) return null;
  if (fee !== null && !within(fee, 0, 10)) return null;
  const out: EtfFund = { t, n, aum, fee, cum, cumc };
  if (c) out.c = c;
  if (hold !== undefined) out.hold = hold;
  return out;
}

function validDays(raw: unknown, nf: number, now: number): EtfDay[] | null {
  if (!Array.isArray(raw) || raw.length > DAYS_MAX) return null;
  const out: EtfDay[] = [];
  let prev = 0;
  for (const d of raw) {
    if (!Array.isArray(d) || d.length !== 5) return null;
    const [ts, usd, coin, px, per] = d as unknown[];
    if (!within(ts, ETF_LAUNCH - 7 * DAY, now + 2 * DAY) || ts % DAY !== 0 || ts <= prev) return null;
    if (!within(usd, -USD_K_MAX, USD_K_MAX) || !within(coin, -BTC_MAX, BTC_MAX) || !within(px, 0, PX_MAX)) return null;
    if (!Array.isArray(per) || per.length !== nf) return null;
    const row: (number | null)[] = [];
    for (const v of per) {
      if (v !== null && !within(v, -USD_K_MAX, USD_K_MAX)) return null;
      row.push(v as number | null);
    }
    out.push([ts, usd, coin, px, row]);
    prev = ts;
  }
  return out;
}

/** Ряд активов: дни по возрастанию, суммы правдоподобные; иначе — ряда нет (потоки остаются). */
function validTna(raw: unknown, now: number): [number, number][] | null {
  if (!Array.isArray(raw) || raw.length > DAYS_MAX) return null;
  const out: [number, number][] = [];
  let prev = 0;
  for (const d of raw) {
    if (!Array.isArray(d) || d.length !== 2) return null;
    const [ts, v] = d as unknown[];
    if (!within(ts, ETF_LAUNCH, now + 2 * DAY) || ts % DAY !== 0 || ts <= prev || !within(v, TNA_MIN, TNA_MAX)) return null;
    out.push([ts, v]);
    prev = ts;
  }
  return out;
}

function validCoin(raw: unknown, now: number): EtfCoin | null {
  if (!isObj(raw) || !Array.isArray(raw["funds"]) || raw["funds"].length > FUNDS_MAX) return null;
  const funds: EtfFund[] = [];
  const seen = new Set<string>();
  for (const f of raw["funds"]) {
    const ok = validFund(f);
    if (!ok || seen.has(ok.t)) return null;
    seen.add(ok.t);
    funds.push(ok);
  }
  const days = validDays(raw["days"], funds.length, now);
  if (!days) return null;
  const { px, through, share } = raw;
  if (px !== undefined && !within(px, 0, PX_MAX)) return null;
  if (through !== undefined && (typeof through !== "string" || (through !== "" && !DATE.test(through)))) return null;
  if (share !== null && !within(share, 0, 100)) return null;
  const out: EtfCoin = { funds, days, share };
  if (px !== undefined) out.px = px;
  if (through) out.through = through;
  const tna = validTna(raw["tna"], now);
  if (tna?.length) out.tna = tna;
  return out;
}

/** Строка держателя в нынешнем виде. Старый сервер присылал держателей объектом — такое не годится. */
export function holderRow(r: unknown): r is BtcHolder {
  return Array.isArray(r) && r.length === 6 && typeof r[0] === "string" && r[0].length > 0 && r[0].length <= NAME_MAX
    && (r[1] === "FUND" || r[1] === "COMPANY") && typeof r[2] === "string" && COUNTRY.test(r[2])
    && typeof r[3] === "string" && TICKER.test(r[3]) && within(r[4], 0, BTC_MAX) && within(r[5], 0, 4e9);
}

function validCme(raw: unknown): number[][] | null {
  if (!Array.isArray(raw) || raw.length > CME_MAX) return null;
  for (const r of raw) {
    if (!Array.isArray(r) || r.length !== 10 || !r.every(isNum) || !within(r[0], ETF_LAUNCH - 3650 * DAY, 4e9)) return null;
    if (r.slice(1).some((v: number) => v < 0 || v > BTC_MAX)) return null;
  }
  return raw.map((r: number[]) => [...r]);
}

/**
 * Проверенная копия ответа /api/etf или null. Потоки фондов — главное:
 * любая ошибка в них — ответ не годится. Дополнения (держатели, CME) с
 * ошибкой просто не попадают в копию. Чего в ответе больше нет (премия
 * Coinbase из старых ответов и копий на телефоне), в копию тоже не идёт.
 * now — «сейчас», unix с (по умолчанию — часы телефона).
 */
export function validEtf(raw: unknown, now: number = Date.now() / 1000): EtfReply | null {
  if (!isObj(raw) || raw["ok"] !== true || !isObj(raw["coins"]) || !within(raw["at"], ETF_LAUNCH, now + 7 * DAY)) return null;
  const btc = validCoin(raw["coins"]["btc"], now);
  if (!btc || !btc.days.length) return null;
  const out: EtfReply = { ok: true, coins: { btc }, at: raw["at"] };
  if (Array.isArray(raw["holders"])) out.holders = raw["holders"].filter(holderRow).slice(0, HOLDERS_MAX).map((r) => [...r] as BtcHolder);
  const cme = isObj(raw["cme"]) ? validCme(raw["cme"]["btc"]) : null;
  if (cme?.length) out.cme = { btc: cme };
  return out;
}

/* --------------------------------------------------------------------- */

/** Сколько новых биткоинов за сутки: 144 блока × награда за блок. */
export function minedPerDay(ts: number): number {
  if (ts < 1_713_571_200) return 900; // до халвинга 20 апреля 2024
  if (ts < 1_838_900_000) return 450; // до следующего — по оценке ≈ 9 апреля 2028
  return 225;
}

/** Столбец графика: с a по b (начала суток), поток $ тыс., монеты, цена в конце, потоки фондов. */
export interface Bucket { a: number; b: number; usd: number; coin: number; px: number; per: number[] }

export function daily(days: EtfDay[], nf: number): Bucket[] {
  return days.map((d) => ({ a: d[0], b: d[0], usd: d[1], coin: d[2], px: d[3], per: Array.from({ length: nf }, (_, i) => d[4][i] ?? 0) }));
}

/** Недели с понедельника: на годе и всей истории дневные столбцы сливаются в шум. */
export function weekly(days: EtfDay[], nf: number): Bucket[] {
  const out: Bucket[] = [];
  const week = (ts: number) => Math.floor((ts / DAY + 3) / 7); // 1 января 1970 — четверг
  for (const d of days) {
    const last = out[out.length - 1];
    if (last && week(last.a) === week(d[0])) {
      last.b = d[0];
      last.usd += d[1];
      last.coin += d[2];
      if (d[3]) last.px = d[3];
      d[4].forEach((v, i) => { if (i < nf) last.per[i]! += v ?? 0; });
    } else {
      out.push({ a: d[0], b: d[0], usd: d[1], coin: d[2], px: d[3], per: Array.from({ length: nf }, (_, i) => d[4][i] ?? 0) });
    }
  }
  return out;
}

export type Range = "30" | "90" | "365" | "all";
export const RANGES: readonly Range[] = ["30", "90", "365", "all"];

/** Дни за последние n суток до последнего дня (включительно). */
export function lastDays(days: EtfDay[], n: number): EtfDay[] {
  const end = days[days.length - 1]?.[0] ?? 0;
  return days.filter((d) => d[0] > end - n * DAY);
}

/** Столбцы графика: 30 и 90 дней — по дням, год и вся история — по неделям. */
export function chartView(days: EtfDay[], nf: number, range: Range): Bucket[] {
  const src = range === "all" ? days : lastDays(days, Number(range));
  return range === "30" || range === "90" ? daily(src, nf) : weekly(src, nf);
}

/** Накоплено с запуска к концу каждого столбца — от всей истории, а не от начала окна. */
export function cumulative(view: Bucket[], days: EtfDay[]): number[] {
  const first = view[0]?.a ?? 0;
  let acc = days.filter((d) => d[0] < first).reduce((s, d) => s + d[1], 0);
  return view.map((b) => (acc += b.usd));
}

export interface EtfStats {
  /** Последний день. */
  last: EtfDay;
  /** За 7 и 30 дней и с запуска, $. */
  d7: number;
  d30: number;
  cum: number;
  /** Дней подряд в ту же сторону, что последний, и сама сторона. */
  streak: number;
  sign: number;
  /** Монет за 30 дней у фондов и намайнено за те же 30 суток. */
  c30: number;
  mined: number;
  best: EtfDay;
  worst: EtfDay;
  /** Самые длинные серии притоков и оттоков: дней и с какого дня. */
  runs: { up: { n: number; at: number }; dn: { n: number; at: number } };
  /** Лучший и худший завершённый месяц: [начало месяца, $ тыс.]. */
  bestM: [number, number] | null;
  worstM: [number, number] | null;
  /** Активы фондов, $, и их запас, BTC; откуда — сводка TFTC или свои оценки по фондам. */
  aum: number;
  held: number;
  /** Доля запаса от монет в обращении, %. */
  share: number;
  src: "tna" | "funds";
}

/** Итоги экрана. now — «сейчас», unix с: идущий месяц в рекорды не попадает. */
export function etfStats(c: EtfCoin, now: number): EtfStats | null {
  const days = c.days;
  const last = days[days.length - 1];
  if (!last) return null;
  const end = last[0];
  const sumU = (ds: EtfDay[]) => ds.reduce((s, d) => s + d[1], 0) * 1000;
  const sign = Math.sign(last[1]);
  let streak = 0;
  for (let i = days.length - 1; i >= 0 && sign !== 0 && Math.sign(days[i]![1]) === sign; i--) streak++;
  let best = days[0]!;
  let worst = days[0]!;
  const runs = { up: { n: 0, at: 0 }, dn: { n: 0, at: 0 } };
  let run = 0;
  let runSign = 0;
  let runAt = 0;
  for (const d of days) {
    if (d[1] > best[1]) best = d;
    if (d[1] < worst[1]) worst = d;
    const s = Math.sign(d[1]);
    if (s !== 0 && s === runSign) run++;
    else {
      run = s === 0 ? 0 : 1;
      runSign = s;
      runAt = d[0];
    }
    if (runSign > 0 && run > runs.up.n) runs.up = { n: run, at: runAt };
    if (runSign < 0 && run > runs.dn.n) runs.dn = { n: run, at: runAt };
  }
  // Лучший и худший месяц — только завершённые: «худший месяц — октябрь»
  // посреди октября вводил бы в заблуждение.
  const months = new Map<number, number>();
  for (const d of days) {
    const m = new Date(d[0] * 1000);
    const key = Date.UTC(m.getUTCFullYear(), m.getUTCMonth(), 1) / 1000;
    months.set(key, (months.get(key) ?? 0) + d[1]);
  }
  const nowM = new Date(Math.max(now, end) * 1000);
  const open = Date.UTC(nowM.getUTCFullYear(), nowM.getUTCMonth(), 1) / 1000;
  let bestM: [number, number] | null = null;
  let worstM: [number, number] | null = null;
  for (const [m, v] of months) {
    if (m >= open) continue;
    if (!bestM || v > bestM[1]) bestM = [m, v];
    if (!worstM || v < worstM[1]) worstM = [m, v];
  }
  const m30 = lastDays(days, 30);
  let mined = 0;
  for (let i = 0; i < 30; i++) mined += minedPerDay(end - i * DAY);
  return {
    last, d7: sumU(lastDays(days, 7)), d30: sumU(m30), cum: sumU(days), streak, sign,
    c30: m30.reduce((s, d) => s + d[2], 0), mined, best, worst, runs, bestM, worstM,
    ...assets(c, now),
  };
}

/** Свежие активы по сводке — не старше недели от последнего дня (как на сервере). */
const TNA_FRESH = 7 * DAY;

/** По скольким последним дням сводки считается запас «сейчас» (медиана). */
const HELD_ANCHOR = 20;

/**
 * Запас всех фондов сейчас, BTC, по сводке TFTC; сводки нет или нет цены — null.
 *
 * «Активы дня ÷ цена дня» шумит: фонды оценивают монеты по цене в 16:00 по
 * Нью-Йорку, а цена дня в наборе — на 21:00 UTC (летом это 17:00 в Нью-Йорке).
 * На 1,3 млн монет разница
 * цен в пару процентов — десятки тысяч BTC за день, которых никто не покупал
 * (на образце 15 октября: +5 902 BTC при потоке +62 BTC). Поэтому каждый из
 * последних HELD_ANCHOR дней сводки переносится на сегодня чистыми потоками
 * после него, и берётся медиана: шум одного дня её не сдвигает.
 */
export function heldNow(c: EtfCoin): number | null {
  const px = new Map(c.days.map((d) => [d[0], d[3]]));
  // Монеты после дня ts — хвостовые суммы потоков в монетах.
  const after = new Map<number, number>();
  let acc = 0;
  for (let i = c.days.length - 1; i >= 0; i--) {
    after.set(c.days[i]![0], acc);
    acc += c.days[i]![2];
  }
  const est = (c.tna ?? []).slice(-HELD_ANCHOR).flatMap(([ts, usd]): number[] => {
    const p = px.get(ts) ?? 0;
    const tail = after.get(ts);
    return p > 0 && tail !== undefined ? [usd / p + tail] : [];
  }).sort((x, y) => x - y);
  const n = est.length;
  if (!n) return null;
  return n % 2 ? est[(n - 1) / 2]! : (est[n / 2 - 1]! + est[n / 2]!) / 2;
}

/** Биткоинов в обращении на момент ts — по расписанию добычи (как supply_at в wt_etf). */
export function supplyAt(ts: number): number {
  const blocks = Math.max(0, Math.floor((ts - 1_713_571_767) / 600));
  return 19_687_500 + Math.min(blocks, 210_000) * 3.125 + Math.max(0, blocks - 210_000) * 1.5625;
}

/**
 * Активы всех фондов, $, их запас, BTC, и доля от монет в обращении, %. По
 * сводке TFTC, если она свежая (heldNow), активы — запас по цене сейчас.
 * Иначе — сумма своих оценок по фондам (отчёты SEC плюс потоки после них).
 */
export function assets(c: EtfCoin, now: number = Date.now() / 1000): { aum: number; held: number; share: number; src: "tna" | "funds" } {
  const lastDay = c.days[c.days.length - 1]?.[0] ?? 0;
  const t = c.tna?.[c.tna.length - 1];
  let price = c.px ?? 0;
  for (let i = c.days.length - 1; i >= 0 && !price; i--) price = c.days[i]![3];
  const anchor = t && t[0] >= lastDay - TNA_FRESH ? heldNow(c) : null;
  const held = anchor ?? c.funds.reduce((s, f) => s + (f.hold ?? 0), 0);
  const aum = anchor !== null && price > 0 ? anchor * price : c.funds.reduce((s, f) => s + f.aum, 0);
  return { aum, held, share: held > 0 ? (held / supplyAt(now)) * 100 : 0, src: anchor !== null && price > 0 ? "tna" : "funds" };
}

/**
 * Запас всех фондов по дням, BTC: сегодняшний (heldNow) минус чистые потоки
 * после каждого дня — с первого дня сводки TFTC. Так изменение запаса за
 * любой срок — ровно чистые потоки фондов за него (как в «спросе против
 * добычи»), без шума цены, по которой сводка оценивает монеты.
 */
export function heldSeries(c: EtfCoin): [number, number][] {
  const first = c.tna?.[0]?.[0];
  const top = heldNow(c);
  if (first === undefined || top === null) return [];
  const out: [number, number][] = [];
  let h = top;
  for (let i = c.days.length - 1; i >= 0 && c.days[i]![0] >= first; i--) {
    out.push([c.days[i]![0], h]);
    h -= c.days[i]![2];
  }
  return out.reverse();
}

export type Period = "d" | "w" | "m" | "all";
export const PERIODS: readonly Period[] = ["d", "w", "m", "all"];

export interface FundTotals {
  /** Фонды с движением от $1 тыс., по убыванию потока ($ тыс.). */
  moving: { f: EtfFund; v: number }[];
  /** Сколько фондов без движения. */
  still: number;
  /** Приток и отток за срок, $ тыс.; самый большой поток по модулю. */
  ins: number;
  outs: number;
  span: number;
}

/** Фонды за срок: день, неделя (7 суток), месяц (30 суток) или с запуска. */
export function fundTotals(c: EtfCoin, period: Period): FundTotals {
  const sum = c.funds.map(() => 0);
  if (period === "all") c.funds.forEach((f, i) => { sum[i] = f.cum / 1000; });
  else {
    const n = period === "d" ? 1 : period === "w" ? 7 : 30;
    for (const d of lastDays(c.days, n)) d[4].forEach((v, i) => { if (i < sum.length) sum[i]! += v ?? 0; });
  }
  const rows = c.funds.map((f, i) => ({ f, v: sum[i]! })).sort((x, y) => y.v - x.v);
  const moving = rows.filter((r) => Math.abs(r.v) >= 1);
  return {
    moving, still: rows.length - moving.length,
    ins: moving.filter((r) => r.v > 0).reduce((s, r) => s + r.v, 0),
    outs: moving.filter((r) => r.v < 0).reduce((s, r) => s + r.v, 0),
    span: Math.max(1, ...moving.map((r) => Math.abs(r.v))),
  };
}

/**
 * Длина полоски фонда или группы CME — доля самой длинной, прямо
 * пропорционально сумме. Раньше был квадратный корень: поток вчетверо больше
 * выглядел лишь вдвое длиннее, и на глаз фонды казались ближе друг к другу,
 * чем на деле. Мелкий поток не пропадает: у полоски есть минимум в 2 px
 * (EtfScreen.css), а сумма написана рядом.
 */
export function barShare(v: number, span: number): number {
  return span > 0 && Number.isFinite(v) ? Math.min(1, Math.abs(v) / span) : 0;
}

/**
 * Какие торговые дни вошли в срок списка фондов: [первый, последний] (начала
 * суток UTC); дней нет — null. Срок считается от последнего дня набора, а не
 * от сегодня: в субботу «День» — это пятница. Без дат на экране это не видно,
 * и пятничные потоки читались бы как сегодняшние.
 */
export function periodSpan(c: EtfCoin, period: Period): [number, number] | null {
  const ds = period === "all" ? c.days : lastDays(c.days, period === "d" ? 1 : period === "w" ? 7 : 30);
  const a = ds[0]?.[0];
  const b = ds[ds.length - 1]?.[0];
  return a !== undefined && b !== undefined ? [a, b] : null;
}

/** Самые большие потоки фондов в столбце — для подсказки под пальцем. */
export function topFunds(funds: EtfFund[], b: Bucket, n = 3): { t: string; v: number }[] {
  return funds.map((f, i) => ({ t: f.t, v: b.per[i] ?? 0 }))
    .filter((x) => Math.abs(x.v) >= 1).sort((x, y) => Math.abs(y.v) - Math.abs(x.v)).slice(0, n);
}

/** Фонд поимённо: его дни, итоги и рекорды — для карточки фонда под строкой списка. */
export interface FundDetail {
  /** Последние дни, когда фонд торговался (поток есть, хоть и нулевой): [начало суток, $ тыс.]. */
  days: [number, number][];
  /** Сумма этих дней, $ тыс. */
  sum: number;
  /** Самый большой приток и отток за день с запуска: [начало суток, $ тыс.]; не было — null. */
  best: [number, number] | null;
  worst: [number, number] | null;
}

/** Карточка фонда i (индекс в c.funds): последние n его торговых дней и рекорды за всю историю. */
export function fundDetail(c: EtfCoin, i: number, n = 60): FundDetail {
  const all: [number, number][] = [];
  for (const d of c.days) {
    const v = d[4][i];
    if (v !== null && v !== undefined) all.push([d[0], v]);
  }
  let best: [number, number] | null = null;
  let worst: [number, number] | null = null;
  for (const x of all) {
    if (x[1] > 0 && (!best || x[1] > best[1])) best = x;
    if (x[1] < 0 && (!worst || x[1] < worst[1])) worst = x;
  }
  const days = all.slice(-n);
  return { days, sum: days.reduce((s, x) => s + x[1], 0), best, worst };
}

/**
 * День потоков ETF словами — «30 октября», по UTC: день набора — начало суток
 * UTC, и в часовом поясе телефона западнее Гринвича он показался бы
 * предыдущим числом («29 октября» в Нью-Йорке).
 */
export function etfDayWord(lang: string, day: number): string {
  try {
    return new Intl.DateTimeFormat(lang, { day: "numeric", month: "long", timeZone: "UTC" }).format(new Date(day * 1000));
  } catch {
    return new Date(day * 1000).toISOString().slice(0, 10);
  }
}

/**
 * Пометка дня к строке о потоках ETF в дайджесте: « (30 октября)», в
 * китайском и японском — полноширинные скобки. Выпуск выходит каждый день,
 * а фонды торгуются по будням: в субботу и воскресенье строка «фонды продали
 * биткоин на 643 млн $» без даты читалась как сегодняшние оттоки, хотя это
 * итог пятницы. Нет дня (старый выпуск) — пусто.
 */
export function etfDayTag(lang: string, day: number | undefined): string {
  if (!day) return "";
  const d = etfDayWord(lang, day);
  return lang === "zh" || lang === "ja" ? `（${d}）` : ` (${d})`;
}

/**
 * Деление «день месяца» на дневном графике — на ближайший торговый день не
 * раньше его (до 3 суток вперёд): деление на воскресенье стояло между
 * столбцами пятницы и понедельника, и подпись «25 окт.» читалась как подпись
 * понедельника. starts — дни столбцов по возрастанию. Рядом торгового дня нет
 * — деление как было.
 */
export function snapToTrading(starts: readonly number[], ts: number): number {
  const hit = starts.find((s) => s >= ts);
  return hit !== undefined && hit - ts <= 3 * DAY ? hit : ts;
}

/** Набор TFTC давно не обновлялся: последний день старше этого (выходные с праздником и задержка сводки — до 5 суток). */
export const STALE_DAYS = 5;

/** Сколько полных суток прошло с последнего дня набора до now (unix с). */
export function staleDays(c: EtfCoin, now: number): number {
  const last = c.days[c.days.length - 1]?.[0] ?? now;
  return Math.max(0, Math.floor((now - last) / DAY));
}

/**
 * Где на графике момент ts. Столбцы и точки стоят по номеру — торговые дни
 * без выходных и праздников, — а деления оси — по календарю. Прямая пропорция
 * по времени ставила «1 окт.» на 30-дневном графике мимо столбца 1 октября
 * (до 1,6 столбца на образце). Здесь момент точки — ровно на её месте xOf(i),
 * между соседними точками — по доле времени, за краями — по крайнему отрезку.
 * times — моменты точек по возрастанию.
 */
export function xAtTime(times: readonly number[], ts: number, xOf: (i: number) => number): number {
  const n = times.length;
  if (n < 2) return xOf(0);
  let lo = 0;
  let hi = n - 1;
  if (ts <= times[0]!) hi = 1;
  else if (ts >= times[n - 1]!) lo = n - 2;
  else {
    while (hi - lo > 1) {
      const m = (lo + hi) >> 1;
      if (times[m]! <= ts) lo = m;
      else hi = m;
    }
  }
  const t0 = times[lo]!;
  const t1 = times[hi]!;
  return xOf(lo) + ((xOf(hi) - xOf(lo)) * (ts - t0)) / Math.max(1, t1 - t0);
}
