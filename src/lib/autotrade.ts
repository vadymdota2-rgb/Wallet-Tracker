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

const step = (v: unknown): boolean => Array.isArray(v) && v.length === 2 && str(v[0]) && num(v[1]);
const funnel = (v: unknown): boolean => isObj(v) && arr(v["steps"], step) && arr(v["without"], step);

const leader = (v: unknown): boolean => isObj(v) && str(v["wallet"]) && nums(v, ["trades", "wins", "pnl", "hold_h"])
  && ["entries", "dsr", "edge", "roi", "worst"].every((k) => opt(v[k], num)) && opt(v["twin"], str)
  && opt(v["hl"], (h) => h === "ok" || h === "wait") && opt(v["near"], str);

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
      && opt(x["kept"], num) && opt(x["banned"], num) && opt(x["hl_ok"], num) && opt(x["hl_wait"], num)
      && opt(x["hl_near"], num) && opt(x["near_total"], num) && opt(x["near_wait"], num)
      && opt(x["hl_out"], (o) => arr(o, (r) => isObj(r) && str(r["wallet"]) && arr(r["fails"], str)))
      && opt(x["near_out"], (o) => arr(o, (r) => isObj(r) && str(r["wallet"]) && str(r["rule"]) && arr(r["fails"], str))))
    && arr(v["positions"], (p) => isObj(p) && str(p["instId"]) && opt(p["upl"], str))
    && opt(skip, (k) => isObj(k) && str(k["coin"]) && side(k["side"]) && str(k["why"]) && num(k["at"]))
    && opt(blocked, (b) => arr(b, str))
    && opt(v["key_problem"], str) && opt(v["skips_24h"], (k) => isObj(k) && Object.values(k).every(num))
    && opt(v["pending"], (k) => isObj(k) && str(k["inst"]) && side(k["side"]) && nums(k, ["px", "at"]))
    && opt(v["scan"], (k) => isObj(k) && typeof k["wallet"] === "string" && nums(k, ["at", "wallets", "hot"]) && bool(k["ok"])
      && opt(k["ws"], (w) => isObj(w) && bool(w["on"]) && nums(w, ["users", "event"])))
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
/** Карточка отбора: числа; у сохранённого — ещё правила, которые он не прошёл бы, и «не всё окно». */
const card = (v: unknown): boolean =>
  isObj(v) && numObj({ ...v, fails: 0, unsure: 0, capped: 0 }) && opt(v["fails"], (a) => arr(a, str))
  && opt(v["unsure"], (a) => arr(a, str)) && opt(v["capped"], bool);
const perp = (v: unknown): boolean => isObj(v) && numObj({ ...v, pos: 0 }) && arr(v["pos"], row("snnnnnnbnnn"));
const profile = (v: unknown): boolean =>
  isObj(v) && num(v["at"]) && opt(v["first"], num) && isObj(v["perp"]) && Object.values(v["perp"]).every(perp)
  && arr(v["spot"], row("snnn")) && isObj(v["portfolio"]) && Object.values(v["portfolio"]).every(numObj)
  && isObj(v["fills"]) && numObj({ ...v["fills"], coins: 0 }) && arr(v["fills"]["coins"], row("snn"))
  && arr(v["orders"], row("ssnnnsb")) && numObj(v["stake"]);

/** Разворот трейдера (/api/owner/autotrade/trader): годный — как есть; отказ с
 *  причиной (ok: false, error) — как есть; мусор — null («нет связи»). */
export function checkTraderDetail(r: unknown): AtTraderDetail | { ok: false; error: string } | null {
  if (isObj(r) && r["ok"] === false && str(r["error"])) return { ok: false, error: r["error"] };
  if (!(isObj(r) && r["ok"] === true && str(r["wallet"]))) return null;
  const now = r["now"];
  return (r["card"] === null || card(r["card"]))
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
  isObj(v) && str(v["wallet"]) && nums(v, ["trades", "wins", "pnl", "accounts", "since"]) && opt(v["last"], num)
  && opt(v["first"], num)
  && opt(v["perp"], (p) => isObj(p) && nums(p, ["closes", "wr", "from", "place"]) && (p["roi"] === null || num(p["roi"]))
    && (p["pf"] === null || num(p["pf"])) && opt(p["loss"], bool))
  && opt(v["card"], card);

/** Портфель элитного трейдера Bitget: свой «Старт» и состояние — как у своего OKX. */
const venue = (b: unknown) => isObj(b) && bool(b["on"]) && (b["live"] === null || live(b["live"]));

export function validAutotrade(v: unknown): v is AutotradeReply {
  return isObj(v) && v["ok"] === true
    && bool(v["on"])
    && opt(v["accounts"], (a) => arr(a, account)) && opt(v["kept"], (a) => arr(a, kept))
    && opt(v["banned"], (a) => arr(a, (b) => isObj(b) && str(b["wallet"]) && num(b["at"])))
    && (v["live"] === null || live(v["live"]))
    && opt(v["bitget"], venue);
}

/** Ответ кнопки: годный — как есть; отказ с причиной (ok: false, error) —
 *  как есть, чтобы вкладка назвала причину; всё остальное — null («нет связи»). */
export function checkAutotrade<T extends { ok?: unknown }>(r: T | null): T | null {
  if (r === null) return null;
  const o: unknown = r;
  if (isObj(o) && o["ok"] === false && str(o["error"])) return r;
  return validAutotrade(r) ? r : null;
}

/** Опрос сохранённых по кругу: один кошелёк раз в SCAN_SEC секунд (служба: 12 — пять в минуту). */
const SCAN_SEC = 12;

/** Длина круга опроса для n сохранённых: «48 с круг», «3 мин круг». */
export function lapText(n: number): string {
  const sec = Math.max(0, n) * SCAN_SEC;
  return sec < 60 ? `${sec} с круг` : `${Math.ceil(sec / 60)} мин круг`;
}

/** Пояснения к правилам отбора (воронка во вкладке) — по началу названия
 *  правила службы (core.trader_rules); числа — в самом названии. */
const RULE_HINTS: readonly (readonly [RegExp, string])[] = [
  [/^от \d+ закрытых позиций/, "позиция — заход от нуля до нуля, сколькими частями ни закрывалась; меньше — это ещё удача, а не умение"],
  [/^торгует от/, "по базе — первая его сделка в окне; при сверке с Hyperliquid — возраст счёта (первая фьючерсная сделка, из профиля)"],
  [/^торговал за последние/, "последняя сделка — не раньше: бросил торговать — сигналов не будет"],
  [/^не скальпер/, "копия входит примерно через минуту — короткие позиции мы не успеем повторить"],
  [/^запас на опоздание/, "средний ход цены от его входа до выхода: минута опоздания и комиссии съедают около 0,15–0,2 %"],
  [/^позиции не дольше/, "каждую позицию закрывал полностью за этот срок, и открытой старше нет; только для отбора — копию держим, сколько держит он"],
  [/^без ликвидаций/, "ни одной ликвидации за полгода"],
  [/^убыток позиции/, "самый большой минус одной позиции от его капитала при открытии — без «бомб»; при сверке с Hyperliquid — и открытой сейчас (сидит в минусе — тоже)"],
  [/^не усредняет убытки/, "доливы в убыточную позицию — признак того, кто не закрывает убытки: годами в плюсе, пока одна позиция не обнулит"],
  [/^пополнял счёт в убытке/, "позиция в минусе, а он довносил деньги (от 25 % капитала при открытии) — спасал позицию; сверка — по истории счёта Hyperliquid"],
  [/^оборот не больше/, "каждая сделка — от его капитала на неё (пополнения не раздувают); больше — маркет-мейкер или робот: копировать нечего"],
  [/^профит-фактор/, "сумма закрытий в плюс к сумме в минус: мелкие плюсы не прячут большой минус"],
  [/^умение доказано/, "вероятность, что его дневной доход за вычетом движения BTC — умение, а не удача среди тысяч счетов (дефлированный коэффициент Шарпа)"],
];

/** Правила отбора кандидатов (служба: core.trader_rules, правило владельца 11.12.2026) — одной строкой. */
export const RULES_TEXT = "полгода истории — от 25 закрытых позиций за 180 дней, торгуют от 60 дней и торговали за последние 14; "
  + "не скальперы (короче 20 минут — меньше половины позиций); запас на опоздание — ход цены в их пользу от 0,3 % за позицию; "
  + "без ликвидаций; убыток одной позиции — не больше 25 % капитала (долгие позиции — можно); доливали в минус реже чем "
  + "в каждой третьей позиции; счёт в убытке пополняли не больше 2 раз; оборот — не больше 50 капиталов в сутки (не роботы); "
  + "профит-фактор от 1,5; умение доказано — дефлированный Шарп от 50 % (дневной доход за вычетом движения BTC, с поправкой "
  + "на выбор лучших из многих); порядок — по умению";

/** Пояснение к правилу отбора с разделителем («… · »); неизвестное правило — пусто. */
export function ruleHint(name: string): string {
  const hit = RULE_HINTS.find(([re]) => re.test(name));
  return hit ? `${hit[1]} · ` : "";
}

/** «1 день», «2 дня», «5 дней»: число и слово по-русски. */
const days = (n: number): string => {
  const d = n % 10, h = n % 100;
  return `${n} ${d === 1 && h !== 11 ? "день" : d >= 2 && d <= 4 && (h < 12 || h > 14) ? "дня" : "дней"}`;
};

/** Сколько прошло с момента at (мс) до now (правило владельца 06.12.2026:
 *  «1 день назад», «2 дня назад», «1 д 2 ч»): «только что», «12 мин назад»,
 *  «5 ч назад», «2 дня назад», «1 д 2 ч назад». Будущее (часы разошлись) — «только что». */
export function agoText(at: number, now: number): string {
  const min = Math.floor((now - at) / 60_000);
  if (min < 1) return "только что";
  if (min < 60) return `${min} мин назад`;
  const hours = Math.floor(min / 60);
  if (hours < 24) return `${hours} ч назад`;
  const d = Math.floor(hours / 24), h = hours % 24;
  return h ? `${d} д ${h} ч назад` : `${days(d)} назад`;
}

/** Сколько дней счёту трейдера от его первой фьючерсной сделки first (мс)
 *  до now (правило владельца 06.12.2026): «счёту 412 дней», «счёту меньше дня». */
export function ageText(first: number, now: number): string {
  const d = Math.floor((now - first) / 86_400_000);
  return d < 1 ? "счёту меньше дня" : `счёту ${days(d)}`;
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
  chase: "цена хуже 0,7 % от его входа — ждали",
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
  unconfirmed: "исполнение не подтверждено",
  net: "OKX не ответил (сеть или перегрузка) — сигнал ждал повтора",
};

/** Пропуски за сутки строкой: «ключу OKX закрыт рынок — 7 · все 3 стойла заняты — 2». */
export const skipsLine = (k: Record<string, number>): string =>
  Object.entries(k).sort((a, b) => b[1] - a[1]).map(([c, n]) => `${SKIP_LABELS[c] ?? c} — ${n}`).join(" · ");
