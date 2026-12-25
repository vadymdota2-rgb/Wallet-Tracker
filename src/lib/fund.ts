/*
 * Перекосы фандинга (сервер — wt_fund.py: там же — почему биржи такие и что
 * с правами). Проверка ответа сервера и всё, что считает экран, — без React,
 * без сети и без импортов: всё проверяется тестами (tests/fund.test.ts,
 * tests/fund.props.test.ts).
 *
 * Только децентрализованные биржи (правило владельца 19.12.2026; Paradex
 * убран 20.12.2026 — их условия запрещают). Главное число строки — ставка в
 * сутки: так она сравнима с любой площадкой, как бы часто та ни платила.
 */

/** Строка доски — тот же договор, что Row в wt_fund.py и tests/fixtures/fund.json. */
export interface FundRow {
  sym: string;
  /** Биржа: hl, dydx, lighter. */
  ex: string;
  /** Ставка за одну выплату, %. */
  rate: number;
  /** Она же в сутки, %: только ею биржи и сравнимы. */
  day: number;
  /** Выплат в сутки: 24 — каждый час, 3 — раз в восемь часов. */
  per: number;
  /** Открытый интерес, $ (0 — биржа не отдаёт). */
  oi: number;
  /** Оборот за сутки, $ (0 — биржа не отдаёт). */
  vol: number;
  /** Следующая выплата, unix с (0 — не знаем). */
  next: number;
}

/** Страница доски — ответ /api/fund. */
export interface FundPage {
  total: number;
  rows: FundRow[];
}

/**
 * Биржи — порядок и названия здесь, а не на сервере: сервер отдаёт только
 * собравшиеся доски, и кнопки есть ровно у них. Значок — свой файл
 * (html/coins/venues/): официальный значок биржи с её же сайта (180–256 px
 * или вектор — резкий и на экранах ×3, где на 28 px нужно 84 точки), только
 * чтобы назвать биржу; не с CoinGecko — там 50 px, и это чужой сервис. Не
 * пришёл — буква в кружке.
 */
export const FUND_VENUES: readonly { id: string; name: string; logo: string }[] = [
  { id: "hl", name: "Hyperliquid", logo: "/coins/venues/hyperliquid.png" },
  { id: "dydx", name: "dYdX", logo: "/coins/venues/dydx.svg" },
  { id: "lighter", name: "Lighter", logo: "/coins/venues/lighter.png" },
];

/** Строк на странице доски (сервер кладёт столько же в общую выгрузку). */
export const FUND_PAGE = 20;
/** Сервер: ставка больше 5 % за выплату — сбой, интерес и оборот — до 1e13 $. */
const RATE_MAX = 5;
const USD_MAX = 1e13;
/** Строк в доске больше не бывает (сервер — ROWS_MAX). */
const ROWS_MAX = 5000;
const SYM = /^[A-Z0-9]{1,20}$/;
/** Строк в ответе поиска не больше (сервер — LIMIT_MAX). */
const FIND_MAX = 50;

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const known = (ex: unknown): ex is string => FUND_VENUES.some((v) => v.id === ex);

/** Название биржи; чужая — пусто (такой строки экран не покажет). */
export function venueName(ex: string): string {
  return FUND_VENUES.find((v) => v.id === ex)?.name ?? "";
}

/**
 * Строка от сервера — или null, если она не годится: тикер не латиница и
 * цифры, биржа чужая, число не число, ставка за пределом, суточная ставка не
 * сходится со ставкой за выплату. Сломанная строка не роняет экран — её
 * просто нет.
 */
export function validFundRow(x: unknown): FundRow | null {
  if (typeof x !== "object" || x === null) return null;
  const r = x as Record<string, unknown>;
  const { sym, ex, rate, day, per, oi, vol, next } = r;
  if (typeof sym !== "string" || !SYM.test(sym) || !known(ex)) return null;
  if (!isNum(rate) || !isNum(day) || !isNum(per) || !isNum(oi) || !isNum(vol) || !isNum(next)) return null;
  if (rate === 0 || Math.abs(rate) > RATE_MAX || per < 1 || per > 24) return null;
  if (Math.abs(day - rate * per) > 1e-6 * Math.max(1, Math.abs(day))) return null;
  if (oi < 0 || oi > USD_MAX || vol < 0 || vol > USD_MAX || next < 0 || !Number.isInteger(next)) return null;
  return { sym, ex, rate, day, per, oi, vol, next };
}

/** Строки доски: только годные, не больше ROWS_MAX. Не список — пусто. */
export function validRows(x: unknown): FundRow[] {
  if (!Array.isArray(x)) return [];
  const out: FundRow[] = [];
  for (const r of x.slice(0, ROWS_MAX)) {
    const ok = validFundRow(r);
    if (ok) out.push(ok);
  }
  return out;
}

/** Ответ /api/fund — или null (сбой сервера, чужой ответ). */
export function validPage(x: unknown): FundPage | null {
  if (typeof x !== "object" || x === null) return null;
  const r = x as Record<string, unknown>;
  if (r["ok"] !== true || !isNum(r["total"]) || r["total"] < 0 || !Number.isInteger(r["total"])) return null;
  return { total: r["total"], rows: validRows(r["rows"]) };
}

/** Ответ поиска /api/fund?q=: монета на всех биржах. */
export interface FundFind {
  q: string;
  rows: FundRow[];
}

/**
 * Запрос поиска монеты (просьба владельца 20.12.2026) — как тикер: латиница и
 * цифры заглавными, не длиннее 20. «btc-usd» → «BTCUSD» (сервер сам снимет
 * USD), «бтк» → пусто: такой монеты на биржах нет, и спрашивать незачем.
 */
export const cleanQuery = (s: string): string => s.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 20);

/** Ответ поиска — или null (сбой сервера, чужой ответ). Строки проверяются, как у досок. */
export function validFind(x: unknown): FundFind | null {
  if (typeof x !== "object" || x === null) return null;
  const r = x as Record<string, unknown>;
  const q = r["q"];
  if (r["ok"] !== true || typeof q !== "string" || !SYM.test(q)) return null;
  return { q, rows: validRows(r["rows"]).slice(0, FIND_MAX) };
}

/** Сколько строк в доске всего — для страниц; не число — 0. */
export function boardTotal(counts: Record<string, unknown> | undefined, ex: string, first: number): number {
  const n = counts?.[ex];
  return isNum(n) && n >= 0 ? Math.max(Math.floor(n), first) : first;
}

/** Страниц в доске: хотя бы одна. */
export function pageCount(total: number, size = FUND_PAGE): number {
  return Math.max(1, Math.ceil(Math.max(0, total) / size));
}

/** Самая маленькая ставка, которую пишем числом, %; меньше — «<0,000001%». */
export const RATE_TINY = 1e-6;

/**
 * Знаков после запятой у ставки в %: две значащие цифры, от 2 до 6.
 * Ревизия 25.12.2026: при двух знаках ставка 0,0030 % в сутки выглядела
 * «+0,00%», а 0,000014 % за выплату — «0,0000%»: ноль, которого нет (вживую
 * — 8 и 2 строки из 387).
 */
export function rateDigits(v: number): number {
  const a = Math.abs(v);
  if (!(a > 0) || a >= 0.1) return 2;
  return Math.min(6, 1 - Math.floor(Math.log10(a)));
}

/** Часов между выплатами: 1 — каждый час, 8 — раз в восемь. */
export const everyHours = (per: number): number => Math.max(1, Math.round(24 / (per || 1)));

/** Деньги за одну выплату с позиции size, $ (знак — не здесь: сторона подписана словами). */
export const payAmount = (size: number, f: FundRow): number => (size * Math.abs(f.rate)) / 100;

/** Деньги в сутки с позиции size, $. */
export const dayAmount = (size: number, f: FundRow): number => (size * Math.abs(f.day)) / 100;

/** Выплата наступила — столько секунд пишем «сейчас»: деньги в эти секунды и списывают. */
export const PAY_NOW = 60;
/** Выплата прошла давно — сутки и больше: строка из старой выгрузки, отсчёта нет. */
export const PAY_OLD = 86_400;

/**
 * Сколько до выплаты: часы, минуты, секунды; время выплаты неизвестно — null.
 * До часа экран пишет минуты с секундами, дальше — часы с минутами.
 *
 * Выплата наступила (первые PAY_NOW секунд после неё) — нули, «сейчас». Дальше — до
 * следующей по расписанию: биржа платит каждые 24/per часов, и следующая
 * выплата известна точно, а сервер пришлёт новую доску не сразу (круг —
 * десять минут). Раньше здесь до прихода доски стояло «сейчас», хотя выплата
 * уже прошла. Прошла сутки назад и больше — строка старая, отсчёта нет: не
 * знаем — не показываем. До выплаты дольше шага биржи — часы телефона
 * отстают: тоже не показываем.
 */
export function leftParts(next: number, now: number, per: number): { h: number; m: number; s: number } | null {
  if (!next) return null;
  const late = Math.floor(now - next);
  if (late >= PAY_OLD) return null;
  const step = everyHours(per) * 3600;
  let sec = Math.floor(next - now);
  /* До выплаты дольше одного шага биржи не бывает: значит, часы телефона
     отстают (ревизия 20.12.2026 — на 10 дней отсчёт показал бы «240ч»).
     Не знаем, сколько на самом деле, — не показываем. */
  if (sec > step) return null;
  if (late >= 0) {
    // Прошла: сколько от последней по расписанию — и до следующей.
    const since = late % step;
    sec = since < PAY_NOW ? 0 : step - since;
  }
  return { h: Math.floor(sec / 3600), m: Math.floor((sec % 3600) / 60), s: sec % 60 };
}
