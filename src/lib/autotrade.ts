/**
 * Автоторговля — проверка ответа сервера (/api/owner/autotrade) до показа.
 *
 * Без React и сети. Ответ, где хоть одно поле, которое рисует вкладка, не
 * того типа (строка вместо числа, NaN, бесконечность, не массив), —
 * отвергается целиком: вкладка скажет «нет связи», а не упадёт и не
 * покажет мусор как цифры. Договор с сервером — тот же образец
 * (tests/fixtures/autotrade_*.json) и тест, который гоняет эту проверку
 * через Node на ответах сервера (tests/test_autotrade_contract.py).
 */
import type { AtAccountDetail, AtLiveOpen, AtTraderDetail, AutotradeReply } from "./types";

type Obj = Record<string, unknown>;

const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const str = (v: unknown): v is string => typeof v === "string";
const bool = (v: unknown): v is boolean => typeof v === "boolean";
/** Необязательное поле: нет, null или нужного типа. */
const opt = (v: unknown, ok: (x: unknown) => boolean): boolean => v === undefined || v === null || ok(v);
const arr = (v: unknown, ok: (x: unknown) => boolean): boolean => Array.isArray(v) && v.every(ok);
const nums = (o: Obj, keys: readonly string[]): boolean => keys.every((k) => num(o[k]));
const pair = (v: unknown): boolean => Array.isArray(v) && v.length === 2 && num(v[0]) && num(v[1]);
const side = (v: unknown): boolean => v === 1 || v === -1;

const STATS = ["trades", "win_pct", "avg_win", "avg_loss", "net", "max_dd", "worst_streak", "worst_streak_usd",
  "open", "unrealized", "max_mae", "longest_h", "fees"] as const;

const stats = (v: unknown): boolean => isObj(v) && nums(v, STATS) && (v["pf"] === null || num(v["pf"]));

const group = (v: unknown): boolean => isObj(v) && str(v["key"]) && stats(v);

const step = (v: unknown): boolean => Array.isArray(v) && v.length === 2 && str(v[0]) && num(v[1]);
const funnel = (v: unknown): boolean => isObj(v) && arr(v["steps"], step) && arr(v["without"], step);

const leader = (v: unknown): boolean => isObj(v) && str(v["wallet"]) && nums(v, ["trades", "wins", "pnl", "hold_h"]);

const trade = (v: unknown): boolean =>
  isObj(v) && str(v["coin"]) && side(v["side"])
  && nums(v, ["entry", "exit", "px_in", "px_out", "usd", "pct", "mae", "held_h"])
  && str(v["wallet"]) && str(v["why"]);

/** Итог бэктеста «сделки отобранных трейдеров из базы на нашей модели» (WhaleScanner/tools/autotrade_replay.py).
 *  Итог прежних версий (на сервере мог остаться в latest/: со сверкой, калибровкой, свечами OKX —
 *  venue, мейкером — fee_maker_pct) сюда не проходит — вкладка покажет «итога ещё нет» до пересчёта. */
function summary(v: unknown): boolean {
  if (!isObj(v)) return false;
  const c = v["criteria"], p = v["period"], s = v["sizing"], d = v["data"], k = v["skips"];
  return num(v["generated_at"]) && bool(v["verdict"])
    && isObj(c) && nums(c, ["pf_ge", "trades_ge", "max_dd_le"])
    && isObj(p) && nums(p, ["from", "to"])
    && isObj(s) && nums(s, ["deposit", "deposit_end", "leverage", "max_margin_pct", "fee_taker_pct", "slot_pct"])
    && str(s["margin_mode"]) && s["fee_maker_pct"] === undefined
    && v["check"] === undefined && v["calibration"] === undefined && v["venue"] === undefined
    && num(v["funding"])
    && isObj(d) && nums(d, ["signals", "requests", "errors"])
    && ["full", "first", "last"].every((x) => stats(v[x]))
    && arr(v["equity"], pair)
    && ["by_coin", "by_exit", "by_wallet"].every((x) => arr(v[x], group))
    && isObj(k) && Object.values(k).every(num) && num(v["per_day"])
    && arr(v["trades"], trade)
    && arr(v["active"], trade)
    && pair(v["halves"])
    && isObj(v["leaders"]) && arr(v["leaders"]["days"], pair) && arr(v["leaders"]["last"], leader);
}

const liveOpen = (v: unknown): boolean =>
  isObj(v) && str(v["coin"]) && str(v["inst"]) && side(v["side"])
  && nums(v, ["opened", "px", "notional"]) && ["mark", "upl", "liq", "margin_pct", "lev", "slot", "slot_cap"].every((k) => opt(v[k], num))
  && opt(v["td"], str)
  && opt(v["wallet"], str) && opt(v["exit_why"], str) && opt(v["exit_maker"], bool);

const liveTrade = (v: unknown): boolean =>
  isObj(v) && str(v["coin"]) && str(v["inst"]) && side(v["side"])
  && nums(v, ["opened", "closed", "px_in", "px_out", "pnl"]) && str(v["why"]) && opt(v["wallet"], str);

const liveStats = (s: unknown): boolean =>
  isObj(s) && nums(s, ["trades", "win_pct", "net", "avg_win", "avg_loss", "max_dd", "per_day", "fees", "funding"])
  && (s["pf"] === null || num(s["pf"]));

function live(v: unknown): boolean {
  if (!isObj(v)) return false;
  const skip = v["last_skip"], blocked = v["blocked"];
  return bool(v["alive"]) && num(v["heartbeat"]) && bool(v["simulated"]) && str(v["error"])
    && (v["equity"] === null || num(v["equity"]))
    && arr(v["opens"], liveOpen)
    && opt(v["leaders"], (x) => isObj(x) && nums(x, ["day", "count", "wallets"]) && arr(x["top"], leader) && opt(x["funnel"], funnel)
      && opt(x["kept"], num) && opt(x["banned"], num))
    && arr(v["positions"], (p) => isObj(p) && str(p["instId"]) && opt(p["upl"], str))
    && opt(skip, (k) => isObj(k) && str(k["coin"]) && side(k["side"]) && str(k["why"]) && num(k["at"]))
    && opt(blocked, (b) => arr(b, str))
    && opt(v["key_problem"], str) && opt(v["skips_24h"], (k) => isObj(k) && Object.values(k).every(num))
    && opt(v["pending"], (k) => isObj(k) && str(k["inst"]) && side(k["side"]) && nums(k, ["px", "at"]))
    && opt(v["scan"], (k) => isObj(k) && typeof k["wallet"] === "string" && nums(k, ["at", "wallets", "hot"]) && bool(k["ok"]))
    && arr(v["events"], str)
    && liveStats(v["stats"])
    && arr(v["equity_curve"], pair) && arr(v["trades"], liveTrade);
}

/** Разворот друга (/api/owner/autotrade/account): годный — как есть; отказ с
 *  причиной (ok: false, error) — как есть; мусор — null («нет связи»). */
export function checkAccountDetail(r: unknown): AtAccountDetail | { ok: false; error: string } | null {
  if (isObj(r) && r["ok"] === false && str(r["error"])) return { ok: false, error: r["error"] };
  return isObj(r) && r["ok"] === true && str(r["id"]) && liveStats(r["stats"]) && arr(r["equity_curve"], pair)
    && arr(r["trades"], liveTrade) && arr(r["opens"], liveOpen) && arr(r["events"], str)
    ? r as unknown as AtAccountDetail : null;
}

/** Строка таблицы по образцу: s — строка, n — число, b — да/нет. */
const row = (kinds: string) => (v: unknown): boolean =>
  Array.isArray(v) && v.length === kinds.length
  && v.every((x, i) => (kinds[i] === "s" ? str(x) : kinds[i] === "b" ? bool(x) : num(x)));
/** Объект только из чисел (поля — по желанию). */
const numObj = (v: unknown): boolean => isObj(v) && Object.values(v).every(num);
const perp = (v: unknown): boolean => isObj(v) && numObj({ ...v, pos: 0 }) && arr(v["pos"], row("snnnnnnbnnn"));
const profile = (v: unknown): boolean =>
  isObj(v) && num(v["at"]) && isObj(v["perp"]) && Object.values(v["perp"]).every(perp)
  && arr(v["spot"], row("snnn")) && isObj(v["portfolio"]) && Object.values(v["portfolio"]).every(numObj)
  && isObj(v["fills"]) && numObj({ ...v["fills"], coins: 0 }) && arr(v["fills"]["coins"], row("snn"))
  && arr(v["orders"], row("ssnnnsb")) && numObj(v["stake"]);

/** Разворот трейдера (/api/owner/autotrade/trader): годный — как есть; отказ с
 *  причиной (ok: false, error) — как есть; мусор — null («нет связи»). */
export function checkTraderDetail(r: unknown): AtTraderDetail | { ok: false; error: string } | null {
  if (isObj(r) && r["ok"] === false && str(r["error"])) return { ok: false, error: r["error"] };
  if (!(isObj(r) && r["ok"] === true && str(r["wallet"]))) return null;
  const now = r["now"];
  return (r["card"] === null || numObj(r["card"]))
    && (now === null || (isObj(now) && num(now["at"]) && num(now["acct"]) && arr(now["pos"], row("snnnnbnnn"))))
    && (r["profile"] === null || profile(r["profile"])) && (r["kept"] === null || kept(r["kept"]))
    && isObj(r["ours"]) && nums(r["ours"], ["trades", "wins", "net"]) && arr(r["trades"], liveTrade)
    ? r as unknown as AtTraderDetail : null;
}

/** Ответ годен для вкладки (ok: true) — каждое поле, которое она рисует, нужного типа. */
const account = (v: unknown): boolean =>
  isObj(v) && str(v["id"]) && /^[0-9a-f]{8}$/.test(v["id"] as string) && str(v["name"])
  && bool(v["on"]) && bool(v["alive"]) && bool(v["simulated"]) && (v["equity"] === null || num(v["equity"]))
  && nums(v, ["opens", "trades", "net"]) && str(v["error"]);

const kept = (v: unknown): boolean =>
  isObj(v) && str(v["wallet"]) && nums(v, ["trades", "wins", "pnl", "accounts", "since"]) && opt(v["manual"], bool);

export function validAutotrade(v: unknown): v is AutotradeReply {
  return isObj(v) && v["ok"] === true
    && bool(v["on"]) && bool(v["running"]) && nums(v, ["started", "next"]) && str(v["error"])
    && opt(v["progress"], str) && opt(v["accounts"], (a) => arr(a, account)) && opt(v["kept"], (a) => arr(a, kept))
    && opt(v["banned"], (a) => arr(a, (b) => isObj(b) && str(b["wallet"]) && num(b["at"])))
    && (v["backtest"] === null || summary(v["backtest"]))
    && (v["live"] === null || live(v["live"]));
}

/** Ответ кнопки: годный — как есть; отказ с причиной (ok: false, error) —
 *  как есть, чтобы вкладка назвала причину; всё остальное — null («нет связи»).
 *  Испорчен только итог бэктеста (например, от старой версии) — без него:
 *  реальная торговля и кнопки важнее отчёта. */
export function checkAutotrade<T extends { ok?: unknown }>(r: T | null): T | null {
  if (r === null) return null;
  const o: unknown = r;
  if (isObj(o) && o["ok"] === false && str(o["error"])) return r;
  if (validAutotrade(r)) return r;
  if (isObj(o) && o["backtest"] !== null) {
    const rest = { ...o, backtest: null };
    if (validAutotrade(rest)) return rest as unknown as T;
  }
  return null;
}

/** Опрос сохранённых по кругу: один кошелёк раз в SCAN_SEC секунд (служба: 12 — пять в минуту). */
export const SCAN_SEC = 12;

/** Длина круга опроса для n сохранённых: «48 с круг», «3 мин круг». */
export function lapText(n: number): string {
  const sec = Math.max(0, n) * SCAN_SEC;
  return sec < 60 ? `${sec} с круг` : `${Math.ceil(sec / 60)} мин круг`;
}

/** Ответ на «Пересчитать сейчас» — только известные поля нужных типов; иначе null (как «нет связи»). */
export function checkRun(r: unknown): { ok: boolean; running?: boolean; started?: boolean; error?: string } | null {
  if (!isObj(r) || !bool(r["ok"]) || !opt(r["running"], bool) || !opt(r["started"], bool) || !opt(r["error"], str)) return null;
  const running = r["running"], started = r["started"], error = r["error"];
  return { ok: r["ok"], ...(bool(running) ? { running } : {}), ...(bool(started) ? { started } : {}), ...(str(error) ? { error } : {}) };
}

/** Бэктест: трейдеров в среднем за сутки периода (отбор — на каждые сутки), одна цифра после запятой. */
export function avgLeaders(days: readonly (readonly number[])[]): string {
  const n = days.filter((d) => Number.isFinite(d[1]));
  return n.length ? (n.reduce((s, d) => s + (d[1] ?? 0), 0) / n.length).toFixed(1).replace(/\.0$/, "") : "0";
}

/** Пояснения к правилам отбора (воронка во вкладке) — по началу названия
 *  правила службы (core.trader_rules); числа — в самом названии. */
const RULE_HINTS: readonly (readonly [RegExp, string])[] = [
  [/^\d+–\d+ закрытий/, "сделка — каждое закрытие, и частичное; больше — похоже на бота"],
  [/^винрейт от/, "доля закрытий в плюс — точно, без округления"],
  [/^позиции не дольше/, "каждую позицию закрывал полностью за этот срок, и открытой старше нет; только для отбора — копию держим, сколько держит он"],
  [/^торгует от/, "первая его сделка за 30 дней — не позже этого срока до суток отбора"],
  [/^полностью закрыл от/, "не один удачный заход: заход — позиция, закрытая целиком (или развёрнутая); закрытая частями — всё равно один"],
  [/^закрывал позиции минимум в/, "полные закрытия — хотя бы в стольких разных сутках (UTC) за 30 дней, не все в один день"],
  [/^без ликвидаций/, "ни одной ликвидации за 30 дней"],
  [/^плюсов не меньше/, "сумма закрытий в плюс — не меньше стольких сумм в минус: мелкие плюсы не прячут большой минус"],
  [/^пополнял счёт в убытке/, "позиция в минусе, а его капитал вырос на 25 % и больше — довносил деньги, спасая позицию"],
  [/^ROI за/, "итог закрытий за 30 дней от его капитала на первой сделке окна"],
];

/** Пояснение к правилу отбора с разделителем («… · »); неизвестное правило — пусто. */
export function ruleHint(name: string): string {
  const hit = RULE_HINTS.find(([re]) => re.test(name));
  return hit ? `${hit[1]} · ` : "";
}

/** Запас до ликвидации: на сколько % цена должна пройти против позиции от
 *  нынешней (нет — от цены входа), чтобы OKX её ликвидировал. Цены
 *  ликвидации нет (OKX не дал оценку) — null; уже за ней — 0. */
export function liqGap(op: Pick<AtLiveOpen, "side" | "px" | "mark" | "liq">): number | null {
  const ref = op.mark !== undefined && op.mark > 0 ? op.mark : op.px;
  if (op.liq === undefined || !(op.liq > 0) || !(ref > 0)) return null;
  return Math.max(0, ((op.side > 0 ? ref - op.liq : op.liq - ref) / ref) * 100);
}

/** Запас до ликвидации меньше этого, % — во вкладке предупреждение. */
export const LIQ_NEAR_PCT = 10;

/** Короткое имя контракта: «BTC-USDT-SWAP», «BTC-USD_UM_XPERP-310404» → «BTC». */
export const shortInst = (inst: string): string => inst.replace(/-USDT-SWAP$|-USD[CT]?_UM_XPERP-\d+$/, "");

/** Причины пропуска сигналов (коды службы whale-autotrade) — по-русски. */
export const SKIP_LABELS: Record<string, string> = {
  whale_out: "трейдер уже закрыл позицию",
  chase: "цена хуже 0,6 % от его входа — ждали",
  limit_miss: "рыночный ордер входа не исполнился",
  own_open: "все 3 стойла заняты",
  slot_full: "стойло трейдера занято его позициями целиком",
  own_same: "на бумаге уже позиция бота",
  manual_same: "на бумаге ваша позиция",
  entering: "прошлый ордер входа ещё не проверен",
  unverified: "позиции на счёте не проверены",
  own_unknown: "своя позиция без записи",
  blocked: "OKX не даёт торговать бумагой",
  market: "ключу OKX закрыт рынок",
  no_inst: "бумаги нет на OKX",
  no_price: "нет цены OKX",
  other_asset: "другой актив на OKX",
  illiquid: "неликвидная монета: оборот OKX за сутки меньше 3 млн $",
  no_equity: "доступной маржи нет",
  bad_params: "неверные параметры бумаги",
  min_size: "меньше минимального ордера",
  rejected: "ордер отклонён",
  missed_exit: "выход трейдера не попал в базу — вышли на его следующей сделке",
  unconfirmed: "исполнение не подтверждено",
  net: "OKX не ответил (сеть или перегрузка) — сигнал ждал повтора",
  entered: "вошли",
};

/** Пропуски за сутки строкой: «ключу OKX закрыт рынок — 7 · у бота уже 3 позиции — 2». */
export const skipsLine = (k: Record<string, number>): string =>
  Object.entries(k).sort((a, b) => b[1] - a[1]).map(([c, n]) => `${SKIP_LABELS[c] ?? c} — ${n}`).join(" · ");
