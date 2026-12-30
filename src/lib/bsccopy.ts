/**
 * Копирование спота на BSC (закрытая вкладка владельца) — договор с сервером
 * (/api/owner/bsccopy) и расчёт строк. Без React и сети. Ответ, где хоть одно
 * поле не того типа, отвергается целиком: «нет связи», а не мусор на экране.
 */
export interface BcDeal {
  id: number; leader: string; token: string; sym: string;
  state: "BUYING" | "OPEN" | "SELLING" | "CLOSED" | "SKIPPED";
  /** Секунды: его покупка, наша покупка (0 — не было), закрытие (0 — нет). */
  sig: number; bought: number; closed: number;
  /** Доллары: потрачено и получено с комиссиями; сколько дадут сейчас. */
  cost: number; got: number; mark: number;
  /** Просьба владельца 29.12.2026: доллары за монету — покупка и продажа (у открытой — сколько
   *  дадут сейчас); 0 — неизвестно, нет поля — служба на сервере ещё не обновлена. */
  buy_px?: number; sell_px?: number;
  /** Просьба владельца 30.12.2026: доллары за монету, по которым вошёл трейдер (его первая покупка). */
  his_px?: number;
  moved: boolean; why: string;
}
export interface BcTotal {
  cost: number; got: number; mark: number; live: number; closed: number; wins: number; closed_net: number; skipped: number;
}
export interface BcLeader extends BcTotal { addr: string; active: boolean; added: number }
export interface BcLimit { v: number; lo: number; hi: number }
export type BcSetName = "amount_usd" | "max_above_pct";
export interface BscCopyReply {
  /** Номера своих кошельков (просьба владельца 28.12.2026: «до 10 кошельков»). */
  wallets: number[];
  ok: true; now: number; beat: number; on: boolean; me: string;
  bnb: number | null; bnb_usd: number | null; reserve: number | null;
  set: Record<BcSetName, BcLimit>;
  leaders: BcLeader[]; total: BcTotal; open: BcDeal[]; closed: BcDeal[]; skipped: BcDeal[];
}
export interface BscCopyFail { ok: false; error: string; wallets: number[] }

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const nums = (o: Obj, keys: readonly string[]): boolean => keys.every((k) => num(o[k]));
const arr = (v: unknown, ok: (x: unknown) => boolean): boolean => Array.isArray(v) && v.every(ok);
const addr = (v: unknown): v is string => typeof v === "string" && /^0x[0-9a-f]{40}$/.test(v);
const maybe = (v: unknown): boolean => v === null || num(v);
const later = (v: unknown): boolean => v === undefined || num(v);

const TOTAL = ["cost", "got", "mark", "live", "closed", "wins", "closed_net", "skipped"] as const;
const STATES = ["BUYING", "OPEN", "SELLING", "CLOSED", "SKIPPED"];
const deal = (v: unknown): boolean => isObj(v) && nums(v, ["id", "sig", "bought", "closed", "cost", "got", "mark"])
  && addr(v["leader"]) && addr(v["token"]) && typeof v["sym"] === "string" && typeof v["why"] === "string"
  && later(v["buy_px"]) && later(v["sell_px"]) && later(v["his_px"]) && typeof v["moved"] === "boolean" && STATES.includes(v["state"] as string);
const leader = (v: unknown): boolean => isObj(v) && addr(v["addr"]) && typeof v["active"] === "boolean" && nums(v, ["added", ...TOTAL]);
/** Настройка — внутри своих пределов (предел «выше его цены» бывает 0 — не проверять). */
const limit = (v: unknown): boolean => isObj(v) && num(v["v"]) && num(v["lo"]) && num(v["hi"])
  && v["lo"] >= 0 && v["lo"] <= v["v"] && v["v"] <= v["hi"];

/** Своих кошельков — не больше десяти. */
export const BC_MOST = 10;
/** Первый кошелёк есть всегда; дальше номера по возрастанию. */
const own = (v: unknown): v is number[] => Array.isArray(v) && v[0] === 1
  && v.every((n, i) => Number.isInteger(n) && n <= BC_MOST && (i === 0 || n > v[i - 1]));
/** Наименьший свободный номер для нового кошелька; все заняты — 0. */
export const bcFree = (list: readonly number[]): number => {
  for (let n = 2; n <= BC_MOST; n++) if (!list.includes(n)) return n;
  return 0;
};

export function validBscCopy(v: unknown): v is BscCopyReply {
  return isObj(v) && v["ok"] === true && own(v["wallets"]) && nums(v, ["now", "beat"]) && typeof v["on"] === "boolean"
    && (v["me"] === "" || addr(v["me"])) && maybe(v["bnb"]) && maybe(v["bnb_usd"]) && maybe(v["reserve"])
    && isObj(v["set"]) && limit(v["set"]["amount_usd"]) && (v["set"]["amount_usd"] as BcLimit).lo > 0 && limit(v["set"]["max_above_pct"])
    && arr(v["leaders"], leader) && isObj(v["total"]) && nums(v["total"], TOTAL)
    && arr(v["open"], deal) && arr(v["closed"], deal) && arr(v["skipped"], deal);
}

/** Ответ сервера до показа: по договору, отказ с причиной или ничего. */
export function checkBscCopy(v: unknown): BscCopyReply | BscCopyFail | null {
  if (validBscCopy(v)) return v;
  if (isObj(v) && v["ok"] === false && typeof v["error"] === "string" && own(v["wallets"])) return { ok: false, error: v["error"], wallets: v["wallets"] };
  return null;
}

/** Служба на связи: отметка моложе минуты. */
export const bcAlive = (s: BscCopyReply): boolean => s.beat > 0 && s.now - s.beat < 60;

/** Итог сделки или кошелька: получено и сколько дадут сейчас, минус потраченное. */
export const bcNet = (x: { cost: number; got: number; mark: number }): number => x.got + x.mark - x.cost;

/** На сколько ещё покупок хватит BNB (запас на комиссию не тратится); нет данных — null. */
export function bcRoom(s: BscCopyReply): number | null {
  if (s.bnb === null || s.bnb_usd === null || s.reserve === null) return null;
  return Math.max(0, Math.floor((s.bnb - s.reserve) * s.bnb_usd / s.set.amount_usd.v));
}

/** Доллары с центами: суммы здесь по 5 $, центы важны. */
export function bcUsd(v: number, sign = false): string {
  const a = Math.abs(v).toFixed(2);
  const zero = a === "0.00";
  return `${v < 0 && !zero ? "−" : sign && !zero ? "+" : ""}${a} $`;
}

/** Цена монеты: четыре значащие цифры без степеней — «0.000006871 $». */
export const bcPrice = (v: number): string => `${v.toFixed(Math.min(30, Math.max(2, 3 - Math.floor(Math.log10(v)))))} $`;

/** «куплено по … → продано по … (+114 %)»; цена неизвестна — пусто. Процент — без комиссии сети. */
export function bcPrices(d: BcDeal): string {
  const { buy_px: a = 0, sell_px: b = 0 } = d;
  if (!(a > 0)) return "";
  const p = Math.round((b / a - 1) * 100);
  return `куплено по ${bcPrice(a)}`
    + (b > 0 ? ` → ${d.state === "CLOSED" ? "продано" : "сейчас"} по ${bcPrice(b)} (${p > 0 ? "+" : p < 0 ? "−" : ""}${Math.abs(p)} %)` : "");
}

/** Просьба владельца 30.12.2026: «видно было цену покупки трейдера и процент разницы с нашим входом».
 *  «трейдер купил по … · мы на 5.6 % дороже»; одна из цен неизвестна — пусто. */
export function bcHis(d: BcDeal): string {
  const { buy_px: a = 0, his_px: h = 0 } = d;
  if (!(a > 0 && h > 0)) return "";
  const p = Math.round((a / h - 1) * 1000) / 10;
  return `трейдер купил по ${bcPrice(h)} · мы ${p === 0 ? "по той же цене" : `на ${Math.abs(p)} % ${p > 0 ? "дороже" : "дешевле"}`}`;
}

/** Адрес BSC из поля ввода: пробелы по краям не мешают; не адрес — "". */
export function bcWallet(raw: string): string {
  const w = raw.trim().toLowerCase();
  return addr(w) ? w : "";
}

/** Число из поля ввода в пределах; запятая — тоже точка; не то — null. */
export function bcNumber(raw: string, l: BcLimit): number | null {
  const s = raw.trim().replace(",", ".");
  if (!/^\d+(\.\d+)?$/.test(s)) return null;
  const v = Number(s);
  return v >= l.lo && v <= l.hi ? v : null;
}
