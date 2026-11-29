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
import type { AutotradeReply } from "./types";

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

const checkRow = (v: unknown): boolean =>
  isObj(v) && str(v["coin"]) && side(v["side"]) && nums(v, ["live_in", "live_px_in", "live_px_out", "live_pct"])
  && str(v["live_why"])
  && (v["model_in"] === undefined || (nums(v, ["model_in", "model_px_in", "model_px_out", "model_pct"]) && str(v["model_why"])));

const CHECK = ["from", "live", "matched", "live_only", "model_only", "entry_delay_min", "entry_diff_pct", "exit_diff_pct",
  "pct_diff", "same_exit"] as const;

const numOrNull = (v: unknown): boolean => v === null || num(v);
const accuracy = (v: unknown): boolean =>
  isObj(v) && nums(v, ["decisions", "decisions_same", "pnl_live_pct", "pnl_model_pct", "entry_abs_pct", "exit_abs_pct"])
  && ["decisions_pct", "trades_pct", "pnl_pct"].every((k) => numOrNull(v[k]));

const check = (v: unknown): boolean => isObj(v) && nums(v, CHECK) && arr(v["rows"], checkRow) && opt(v["accuracy"], accuracy);

const calibration = (v: unknown): boolean =>
  isObj(v) && nums(v, ["fee_taker_pct", "fee_maker_pct", "delay_s", "slippage_pct", "impact_pct", "live_sizes"])
  && isObj(v["source"]) && Object.values(v["source"]).every(str)
  && isObj(v["samples"]) && nums(v["samples"], ["delay", "slippage"]);

/** Итог бэктеста-повтора (WhaleScanner/tools/autotrade_replay.py). Итог прежних
 *  версий (на сервере мог остаться в latest/) сюда не проходит — вкладка покажет
 *  «итога ещё нет» до пересчёта (ночью или кнопкой). Сверка и затраты по
 *  живому боту — только при его каталоге (--live-dir). */
function summary(v: unknown): boolean {
  if (!isObj(v)) return false;
  const c = v["criteria"], p = v["period"], s = v["sizing"], d = v["data"], k = v["skips"];
  return num(v["generated_at"]) && bool(v["verdict"])
    && isObj(c) && nums(c, ["pf_ge", "trades_ge", "max_dd_le"])
    && isObj(p) && nums(p, ["from", "to"])
    && isObj(s) && nums(s, ["deposit", "deposit_end", "leverage", "max_margin_pct", "fee_taker_pct", "fee_maker_pct",
      "slippage_pct", "impact_pct", "max_open", "slot_pct"]) && str(s["margin_mode"]) && num(v["funding"])
    && isObj(v["venue"]) && str(v["venue"]["name"]) && nums(v["venue"], ["coins", "blocked"])
    && opt(v["check"], check) && opt(v["calibration"], calibration)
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
  && nums(v, ["opened", "px", "notional"]) && ["mark", "upl", "margin_pct", "lev", "slot", "slot_cap"].every((k) => opt(v[k], num))
  && opt(v["td"], str)
  && opt(v["wallet"], str) && opt(v["exit_why"], str);

const liveTrade = (v: unknown): boolean =>
  isObj(v) && str(v["coin"]) && str(v["inst"]) && side(v["side"])
  && nums(v, ["opened", "closed", "px_in", "px_out", "pnl"]) && str(v["why"]);

function live(v: unknown): boolean {
  if (!isObj(v)) return false;
  const s = v["stats"], skip = v["last_skip"], blocked = v["blocked"];
  return bool(v["alive"]) && num(v["heartbeat"]) && bool(v["simulated"]) && str(v["error"])
    && (v["equity"] === null || num(v["equity"]))
    && arr(v["opens"], liveOpen)
    && opt(v["leaders"], (x) => isObj(x) && nums(x, ["day", "count", "wallets"]) && arr(x["top"], leader) && opt(x["funnel"], funnel))
    && arr(v["positions"], (p) => isObj(p) && str(p["instId"]) && opt(p["upl"], str))
    && opt(skip, (k) => isObj(k) && str(k["coin"]) && side(k["side"]) && str(k["why"]) && num(k["at"]))
    && opt(blocked, (b) => arr(b, str))
    && opt(v["key_problem"], str) && opt(v["skips_24h"], (k) => isObj(k) && Object.values(k).every(num))
    && opt(v["pending"], (k) => isObj(k) && str(k["inst"]) && side(k["side"]) && nums(k, ["px", "at"]))
    && opt(v["scan"], (k) => isObj(k) && str(k["wallet"]) && nums(k, ["at", "wallets"]) && bool(k["ok"]))
    && arr(v["events"], str)
    && isObj(s) && nums(s, ["trades", "win_pct", "net", "avg_win", "avg_loss", "max_dd", "per_day", "fees", "funding"])
    && (s["pf"] === null || num(s["pf"]))
    && arr(v["equity_curve"], pair) && arr(v["trades"], liveTrade);
}

/** Ответ годен для вкладки (ok: true) — каждое поле, которое она рисует, нужного типа. */
export function validAutotrade(v: unknown): v is AutotradeReply {
  return isObj(v) && v["ok"] === true
    && bool(v["on"]) && bool(v["running"]) && nums(v, ["started", "next"]) && str(v["error"])
    && opt(v["progress"], str)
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

/** Короткое имя контракта: «BTC-USDT-SWAP», «BTC-USD_UM_XPERP-310404» → «BTC». */
export const shortInst = (inst: string): string => inst.replace(/-USDT-SWAP$|-USD[CT]?_UM_XPERP-\d+$/, "");

/** Причины пропуска сигналов (коды службы whale-autotrade) — по-русски. */
export const SKIP_LABELS: Record<string, string> = {
  not_leader: "не отобранный трейдер",
  whale_out: "трейдер уже закрыл позицию",
  unseen: "открыта и закрыта между визитами опроса — бот её не видел",
  baseline: "позиция была до первого визита к трейдеру — только запомнили",
  chase: "цена хуже 0,2 % от его входа — ждали",
  limit_miss: "рыночный ордер входа не исполнился",
  own_open: "все 3 стойла заняты",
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
  no_equity: "доступной маржи нет",
  bad_params: "неверные параметры бумаги",
  min_size: "меньше минимального ордера",
  rejected: "ордер отклонён",
  missed_exit: "выход трейдера не попал в базу — вышли на его следующей сделке",
  unconfirmed: "исполнение не подтверждено",
  off: "бот был выключен («Стоп») или служба не работала",
  entered: "вошли",
};

/** Пропуски за сутки строкой: «ключу OKX закрыт рынок — 7 · у бота уже 3 позиции — 2». */
export const skipsLine = (k: Record<string, number>): string =>
  Object.entries(k).sort((a, b) => b[1] - a[1]).map(([c, n]) => `${SKIP_LABELS[c] ?? c} — ${n}`).join(" · ");
