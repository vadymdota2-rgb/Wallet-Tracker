/**
 * Календарь событий: проверка ответа /api/calendar и расчёты экрана —
 * чистые функции (их тестирует node --test без браузера).
 *
 * Договор с сервером — wt_calendar.py: {"ok": true, "at": время сборки,
 * "items": [событие, ...]}. Событие не того вида отбрасывается целиком
 * (остальная лента остаётся), ответ не того вида — null («нет данных»), а не
 * падение экрана.
 */
import type { DictKey } from "../i18n/types";
import type { CalEv, CalReply } from "./types";

/** Вид события на экране и в фильтре. */
export type CalKind = "all" | "macro" | "opt" | "unl" | "list";
export type CalImp = CalEv["imp"];

/** Сколько событий принимаем (с запасом: обычно около сотни). */
export const ITEMS_MAX = 2000;
/** Правдоподобное время события, unix с. */
const T_MIN = 1_600_000_000;
const T_MAX = 2_200_000_000;
const USD_MAX = 1e13;
const PX_MAX = 1e8;
const TEXT_MAX = 140;

/** Код макро-события от сервера → наше название на 16 языках. */
export const MACRO_KEY: Readonly<Record<string, DictKey>> = {
  cpi: "cal_m_cpi", ppi: "cal_m_ppi", nfp: "cal_m_nfp", jolts: "cal_m_jolts", claims: "cal_m_claims",
  gdp: "cal_m_gdp", pce: "cal_m_core_pce", trade: "cal_m_trade", retail: "cal_m_retail", durable: "cal_m_durable",
  housing: "cal_m_housing", minutes: "cal_m_minutes", rate: "cal_m_rate",
};

/** Кто публикует событие — так и называем (имена собственные). */
export const SRC_NAME: Readonly<Record<string, string>> = {
  FED: "Federal Reserve", BLS: "BLS", BEA: "BEA", CENSUS: "Census Bureau", DOL: "US DOL",
  ECB: "ECB", BOE: "Bank of England", BOJ: "Bank of Japan",
};

/**
 * Названия в выпусках дайджеста до 29.12.2026 (тогда макро шло из
 * ForexFactory и Nasdaq текстом, без кода) → наши слова. Порядок важен: ADP
 * проверяется раньше NFP — в обоих есть «Non-Farm».
 */
const LEGACY: readonly (readonly [RegExp, DictKey])[] = [
  [/^Core CPI/i, "cal_m_core_cpi"], [/^CPI/i, "cal_m_cpi"], [/^Core PPI/i, "cal_m_core_ppi"], [/^PPI/i, "cal_m_ppi"],
  [/ADP Non-?Farm/i, "cal_m_adp"], [/Non-?Farm (Employment|Payrolls)/i, "cal_m_nfp"],
  [/Unemployment Rate/i, "cal_m_unemp"], [/Unemployment Claims|Jobless Claims/i, "cal_m_claims"],
  [/Core PCE/i, "cal_m_core_pce"], [/GDP/i, "cal_m_gdp"], [/Retail Sales/i, "cal_m_retail"],
  [/ISM Manufacturing/i, "cal_m_ism_m"], [/ISM Services/i, "cal_m_ism_s"], [/JOLTS/i, "cal_m_jolts"],
  [/Consumer Sentiment|Consumer Confidence/i, "cal_m_sent"], [/FOMC Meeting Minutes/i, "cal_m_minutes"],
  [/Powell|Fed Chair/i, "cal_m_powell"], [/FOMC Member|Fed .*Speaks/i, "cal_m_fedspeak"],
  [/Durable Goods/i, "cal_m_durable"],
  [/Main Refinancing Rate|Official Bank Rate|BOJ Policy Rate|Cash Rate|Overnight Rate|SNB Policy Rate|Monetary Policy Statement|Interest Rate Decision|Policy Rate/i, "cal_m_rate"],
  [/OPEC/i, "cal_m_opec"], [/Bank Holiday/i, "cal_m_holiday"], [/Auction/i, "cal_m_auction"],
  [/Crude Oil Inventories/i, "cal_m_oil"], [/Trade Balance/i, "cal_m_trade"], [/PMI/i, "cal_m_pmi"],
  [/Home Sales|Housing Starts|Building Permits|HPI/i, "cal_m_housing"], [/Speaks|Testifies/i, "cal_m_speech"],
];

/** Название макро-события: по коду, а у старых выпусков — по английскому тексту. */
export function macroKey(e: Pick<CalEv, "m" | "title">): DictKey | null {
  const byCode = e.m === undefined ? undefined : MACRO_KEY[e.m];
  if (byCode) return byCode;
  const title = e.title ?? "";
  return LEGACY.find(([re]) => re.test(title))?.[1] ?? null;
}

/** Ключ названия → тема объяснения «что это и как влияет на крипту». */
export const TOPIC: Readonly<Partial<Record<DictKey, DictKey>>> = {
  cal_m_core_cpi: "cal_x_cpi", cal_m_cpi: "cal_x_cpi", cal_m_core_ppi: "cal_x_ppi", cal_m_ppi: "cal_x_ppi",
  cal_m_adp: "cal_x_adp", cal_m_nfp: "cal_x_nfp", cal_m_unemp: "cal_x_unemp", cal_m_claims: "cal_x_claims",
  cal_m_core_pce: "cal_x_pce", cal_m_gdp: "cal_x_gdp", cal_m_retail: "cal_x_retail", cal_m_ism_m: "cal_x_pmi",
  cal_m_ism_s: "cal_x_pmi", cal_m_pmi: "cal_x_pmi", cal_m_jolts: "cal_x_jolts", cal_m_sent: "cal_x_sent",
  cal_m_minutes: "cal_x_minutes", cal_m_powell: "cal_x_speech", cal_m_fedspeak: "cal_x_speech",
  cal_m_speech: "cal_x_speech", cal_m_durable: "cal_x_durable", cal_m_rate: "cal_x_rate", cal_m_opec: "cal_x_opec",
  cal_m_holiday: "cal_x_holiday", cal_m_auction: "cal_x_auction", cal_m_oil: "cal_x_oil", cal_m_trade: "cal_x_trade",
  cal_m_housing: "cal_x_housing",
};

/** Объяснение события: тема по виду (у макро — по названию). */
export function explainKey(e: CalEv): DictKey {
  if (e.k === "macro") {
    const key = macroKey(e);
    return (key && TOPIC[key]) || "cal_x_other";
  }
  const byKind: Record<Exclude<CalEv["k"], "macro">, DictKey> = {
    fomc: "cal_x_fomc", opt: "cal_x_opt", unl: "cal_x_unl", earn: "cal_x_other", list: "cal_x_list", cme: "cal_x_cme",
  };
  return byKind[e.k];
}

/** Событие дня, а не часа: разлок, решение Банка Японии (час не назначен),
 *  отчёт без часа в старых выпусках дайджеста. */
export const allDay = (e: Pick<CalEv, "k" | "day" | "when">): boolean =>
  e.k === "unl" || (e.k === "macro" && e.day === true) || (e.k === "earn" && e.when === "day");

/** Начало дня по часам телефона — события группируются по местному дню. */
export function dayKey(ts: number): number {
  const d = new Date(ts * 1000);
  d.setHours(0, 0, 0, 0);
  return Math.floor(d.getTime() / 1000);
}

/** Событие прошло: событие часа — через час после начала, событие дня —
 *  когда кончился его день. */
export const isPast = (e: CalEv, nowSec: number): boolean => (allDay(e) ? e.t + 86400 : e.t + 3600) < nowSec;

/** Подходит ли событие под фильтр: макро — с решениями ФРС, экспирации — с CME. */
export function inKind(e: CalEv, kind: CalKind): boolean {
  if (kind === "all") return true;
  if (kind === "macro") return e.k === "macro" || e.k === "fomc";
  if (kind === "opt") return e.k === "opt" || e.k === "cme";
  return e.k === kind;
}

/** Ближайшее важное — назначенное на час и ещё не наступившее: листинг —
 *  уже новость, у события дня нет точного отсчёта. Важного нет — ближайшее. */
export function pickHero(next: readonly CalEv[], nowSec: number): CalEv | null {
  const timed = (e: CalEv) => e.t > nowSec && e.k !== "list";
  return next.find((e) => e.imp === "high" && !allDay(e) && timed(e)) ?? next.find(timed) ?? null;
}

/** Лента по местным дням: [начало дня, события дня] по порядку. */
export function groupDays(list: readonly CalEv[]): [number, CalEv[]][] {
  const out: [number, CalEv[]][] = [];
  for (const e of list) {
    const k = dayKey(e.t);
    const g = out[out.length - 1];
    if (g && g[0] === k) g[1].push(e);
    else out.push([k, [e]]);
  }
  return out;
}

/** «через 2 д 4 ч» / «через 3 ч 5 мин» / «через 12 мин 40 с»: части отсчёта. */
export function countdownParts(sec: number): { d: number; h: number; m: number; s: number } {
  const v = Math.max(0, Math.floor(sec));
  return { d: Math.floor(v / 86400), h: Math.floor((v % 86400) / 3600), m: Math.floor((v % 3600) / 60), s: v % 60 };
}

// ── проверка ответа ────────────────────────────────────────────────────

type Raw = Record<string, unknown>;

const isObj = (v: unknown): v is Raw => typeof v === "object" && v !== null && !Array.isArray(v);
const isInt = (v: unknown, lo: number, hi: number): v is number =>
  typeof v === "number" && Number.isInteger(v) && v >= lo && v <= hi;
const isNum = (v: unknown, lo: number, hi: number): v is number =>
  typeof v === "number" && Number.isFinite(v) && v >= lo && v <= hi;
// Текст источника — без управляющих символов и не длиннее TEXT_MAX.
// eslint-disable-next-line no-control-regex
const isText = (v: unknown): v is string => typeof v === "string" && v.length > 0 && v.length <= TEXT_MAX && !/[\u0000-\u001f\u007f-\u009f]/.test(v);
const IMP: readonly string[] = ["high", "mid", "low"];
const CC: readonly string[] = ["USD", "EUR", "GBP", "JPY"];
const SYM = /^[A-Z0-9]{1,15}$/;

/** Ссылка объявления — только https на саму биржу (как проверяет сервер). */
export function linkOk(url: unknown): url is string {
  if (typeof url !== "string" || url.length > 400) return false;
  try {
    const u = new URL(url);
    return u.protocol === "https:" && !u.username && !u.password && !u.port
      && ["www.okx.com", "okx.com", "announcements.bybit.com", "www.bybit.com", "bybit.com"].includes(u.hostname);
  } catch {
    return false;
  }
}

/** Одно событие ленты: того вида — копия только известных полей, иначе null. */
export function validEv(r: unknown): CalEv | null {
  if (!isObj(r) || !isInt(r["t"], T_MIN, T_MAX) || typeof r["imp"] !== "string" || !IMP.includes(r["imp"])) return null;
  const t = r["t"];
  const imp = r["imp"] as CalImp;
  switch (r["k"]) {
    case "macro": {
      const m = r["m"];
      if (typeof m !== "string" || !MACRO_KEY[m] || typeof r["cc"] !== "string" || !CC.includes(r["cc"])) return null;
      const src = r["src"];
      if (typeof src !== "string" || !SRC_NAME[src]) return null;
      const e: CalEv = { k: "macro", t, imp, m, cc: r["cc"], src };
      if (isText(r["title"])) e.title = r["title"];
      if (r["tent"] === true) e.tent = true;
      if (r["day"] === true) e.day = true;
      return e;
    }
    case "fomc": {
      const e: CalEv = { k: "fomc", t, imp };
      if (r["tent"] === true) e.tent = true;
      return e;
    }
    case "cme":
      return { k: "cme", t, imp };
    case "list": {
      if (!isText(r["title"]) || (r["ex"] !== "OKX" && r["ex"] !== "Bybit") || typeof r["de"] !== "boolean") return null;
      const e: CalEv = { k: "list", t, imp, ex: r["ex"], title: r["title"], de: r["de"] };
      if (r["url"] !== undefined) {
        if (!linkOk(r["url"])) return null;
        e.url = r["url"];
      }
      return e;
    }
    case "opt": {
      const sym = r["sym"];
      if ((sym !== "BTC" && sym !== "ETH") || !isNum(r["n"], 0, USD_MAX) || !isNum(r["mp"], 0, PX_MAX)) return null;
      const pcr = r["pcr"];
      if (pcr !== null && !isNum(pcr, 0, 1e6)) return null;
      const e: CalEv = { k: "opt", t, imp, sym, n: r["n"], mp: r["mp"], pcr };
      if (isNum(r["px"], 0, PX_MAX)) e.px = r["px"];
      return e;
    }
    case "unl": {
      const sym = r["sym"];
      if (typeof sym !== "string" || !SYM.test(sym) || !isNum(r["usd"], 0, USD_MAX)) return null;
      const pct = r["pct"];
      if (pct !== null && pct !== undefined && !isNum(pct, 0, 100)) return null;
      const e: CalEv = { k: "unl", t, imp, sym, usd: r["usd"], pct: pct ?? null };
      if (isText(r["name"])) e.name = r["name"];
      return e;
    }
    default:
      return null;
  }
}

/** Ответ /api/calendar: того вида — с годными событиями по времени, иначе null. */
export function validCal(raw: unknown): CalReply | null {
  if (!isObj(raw) || raw["ok"] !== true || !isInt(raw["at"], T_MIN, T_MAX) || !Array.isArray(raw["items"])) return null;
  const items: CalEv[] = [];
  for (const r of raw["items"].slice(0, ITEMS_MAX)) {
    const e = validEv(r);
    if (e) items.push(e);
  }
  items.sort((a, b) => a.t - b.t);
  return { ok: true, at: raw["at"], items };
}
