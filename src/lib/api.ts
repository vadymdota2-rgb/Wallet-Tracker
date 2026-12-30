/**
 * Запросы к whale_api.py через nginx.
 *
 * Подпись Telegram уходит заголовком `X-Telegram-Init-Data`. Подстановки
 * `?tg=<id>` здесь нет и быть не должно: сервер её больше не принимает, а
 * когда принимал — по одному номеру в адресе открывался чужой аккаунт.
 */
import { checkAccountDetail, checkAutotrade, checkTraderDetail } from "./autotrade";
import { checkBscCopy } from "./bsccopy";
import { initData } from "./telegram";
import { forget, peek, peekAny, remember } from "./memo";
import { HALVING_TTL_MS, clockSkew, pickHalving, validHalving, type HalvingReply } from "./halving";
import { FNG_SAVED_MAX_MS, FNG_TTL_MS, validFng, type FngReply } from "./fng";
import { ETF_TTL_MS, validEtf, type EtfReply } from "./etf";
import { validLiqMap } from "./liqmap";
import { MARKETS_AGE_MAX, validCandles, validMarkets, type MarketsCandles, type MarketsReply } from "./markets";
import { validCal } from "./calendar";
import { validMacro } from "./macro";
import { validScreener, type ScreenReply } from "./screener";
import { DOM_TTL_MS, MCAP_MAX_AGE, MCAP_TTL_MS, validDom, validMcap, type DomReply, type McapReply } from "./dom";
import type {
  Bootstrap, Deal, DigestActReply, DigestCommentsReply, DigestReply, DigestTranslation, FlowRow, LiqMapReply,
  LiqCoinsReply, FundRow, LsRow, MutationResult,
  RotSide, SymbolRow, TokenHist, Trades, UnlocksReply, WalletLive, BscExFlowReply,
  BtcBigReply, BtcFlowReply, BtcRankReply, BtcWalletReply, LsTotals, OptionsReply, LiqsReply, OiHistReply, CalReply, MacroReply,
  AutotradeReply,
} from "./types";

const TIMEOUT_MS = 15000;

/** Код последнего ответа: 0 — сети не было. Нужен опросу, чтобы не долбиться. */
export let lastStatus = 0;

/** Текст отказа по коду последнего ответа: «подождите минуту» и «откройте
 *  заново» человек может исправить сам, а «что-то пошло не так» — нет. */
export const failKey = () =>
  lastStatus === 429 ? "err_rate_limit" : lastStatus === 401 ? "err_session" : "generic_error_retry";

interface Opts {
  method?: string;
  body?: unknown;
  /** Запрос без подписи — для публичных данных. */
  anon?: boolean;
  signal?: AbortSignal;
  /** Своё время ожидания — для тяжёлых ответов, которые сервер считает. */
  timeout?: number;
  /** Отказ сервера вернуть с причиной ({ok:false,error}), а не null:
   *  иначе «уже добавлен» и «лимит» выглядели как сбой связи. */
  reason?: boolean;
}

async function call<T>(path: string, opts: Opts = {}): Promise<T | null> {
  const headers = new Headers();
  if (!opts.anon) {
    const auth = initData();
    if (auth) headers.set("X-Telegram-Init-Data", auth);
  }
  if (opts.body !== undefined) headers.set("Content-Type", "application/json");

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), opts.timeout ?? TIMEOUT_MS);
  const onAbort = () => ctrl.abort();
  opts.signal?.addEventListener("abort", onAbort);
  try {
    const res = await fetch(path, {
      method: opts.method ?? "GET",
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      signal: ctrl.signal,
    });
    lastStatus = res.status;
    if (!res.ok) {
      if (!opts.reason) return null;
      const why = (await res.json().catch(() => null)) as { ok?: boolean } | null;
      return why && typeof why === "object" && why.ok === false ? (why as T) : null;
    }
    return (await res.json()) as T;
  } catch {
    lastStatus = 0;
    return null;
  } finally {
    clearTimeout(timer);
    opts.signal?.removeEventListener("abort", onAbort);
  }
}

/** Ответ годен для памяти: пришёл и не отказ. */
const good = (v: unknown): boolean =>
  v !== null && typeof v === "object" && (v as { ok?: boolean }).ok !== false;

/** Сколько живут ответы в памяти. Живые позиции — минуту, остальное дольше:
 *  сервер и сам пересчитывает их не чаще. */
const TTL = {
  wallet: 60_000,
  token: 10 * 60_000,
  board: 3 * 60_000,
  deals: 5 * 60_000,
};

/** GET из памяти: один путь — один ответ, и экран, и подгрузка ждут его же. */
function cachedGet<T>(path: string, ttl: number, timeout?: number): Promise<T | null> {
  return remember<T | null>(path, ttl, () => call<T>(path, { timeout }), good);
}

/** Полная выгрузка: личное и общее одним запросом. */
export function fetchBootstrap(signal?: AbortSignal): Promise<Bootstrap | null> {
  return call<Bootstrap>("/api/bootstrap", { signal });
}

/** Только общее — когда подписи нет. */
export function fetchMarket(signal?: AbortSignal): Promise<Bootstrap | null> {
  return call<Bootstrap>("/api/market", { anon: true, signal });
}

/**
 * Позиции и остаток одного кошелька — живьём из Hyperliquid. Отдельно от
 * общей выдачи: она собирается для всех разом, а это — по одному кошельку.
 * При запуске подгрузка проходит по всем кошелькам человека заранее.
 */
const walletPath = (addr: string) => `/api/wallet?addr=${encodeURIComponent(addr)}`;
export function fetchWallet(addr: string, _signal?: AbortSignal): Promise<WalletLive | null> {
  return cachedGet<WalletLive>(walletPath(addr), TTL.wallet);
}

/** Почасовые цены BSC-токена за три месяца — из них строятся свечи. */
const tokenPath = (addr: string) => `/api/token?addr=${encodeURIComponent(addr.toLowerCase())}`;
export function fetchTokenHist(addr: string, _signal?: AbortSignal): Promise<TokenHist | null> {
  return cachedGet<TokenHist>(tokenPath(addr), TTL.token);
}
export const peekTokenHist = (addr: string) => peek<TokenHist | null>(tokenPath(addr), TTL.token);

/** Крупнейшие сделки за окно. Окна те же, что в боте: 1h, 24h, 7d, 30d. */
const bigPath = (win: string) => `/api/big?win=${encodeURIComponent(win)}`;
export function fetchBig(win: string, _signal?: AbortSignal): Promise<Trades | null> {
  return cachedGet<Trades>(bigPath(win), TTL.board);
}
export const peekBig = (win: string) => peek<Trades | null>(bigPath(win), TTL.board);

export const addWallet = (addr: string, name: string) =>
  call<MutationResult>("/api/wallets", { method: "POST", body: { addr, name }, reason: true });

export const removeWallet = (addr: string) =>
  call<MutationResult>("/api/wallets/remove", { method: "POST", body: { addr }, reason: true });

export const renameWallet = (addr: string, name: string) =>
  call<MutationResult>("/api/wallets/rename", { method: "POST", body: { addr, name }, reason: true });

export const setThreshold = (usd: number) =>
  call<MutationResult>("/api/threshold", { method: "POST", body: { usd } });

/**
 * Поток денег по всем монетам окна, а не только по попавшим в выгрузку.
 *
 * В выгрузке лежат сорок монет: держать там все за тридцать дней — это
 * тысячи записей с рядами при каждом запуске. Искать человек хочет среди
 * всех, поэтому поиск уходит на сервер.
 */
const flowPath = (win: string, q: string, offset: number, side: string) =>
  `/api/flow?win=${encodeURIComponent(win)}&q=${encodeURIComponent(q)}` +
  `&offset=${offset}&side=${encodeURIComponent(side)}`;
type Page<R> = { ok?: boolean; rows?: R[]; total?: number };
/** Страница лонг/шорта с итогом по выбранному классу — для сводки, когда в
 *  общей выгрузке раздела нет. */
export type LsPage = Page<LsRow> & { sum?: Omit<LsTotals, "rows"> };
export const fetchFlow = (
  win: string,
  q: string,
  offset = 0,
  side = "all",
  _signal?: AbortSignal,
) => cachedGet<Page<FlowRow>>(flowPath(win, q, offset, side), TTL.board);
export const peekFlow = (win: string, q: string, offset = 0, side = "all") =>
  peek<Page<FlowRow> | null>(flowPath(win, q, offset, side), TTL.board);

/** Страница раздела «Лонг / Шорт». Те же правила, что у потока. */
const lsPath = (win: string, q: string, offset: number, side: string, cls: string) =>
  `/api/ls?win=${encodeURIComponent(win)}&q=${encodeURIComponent(q)}` +
  `&offset=${offset}&side=${encodeURIComponent(side)}&cls=${encodeURIComponent(cls)}`;
export const fetchLs = (
  win: string,
  q: string,
  offset = 0,
  side = "all",
  cls = "crypto",
  _signal?: AbortSignal,
) => cachedGet<LsPage>(lsPath(win, q, offset, side, cls), TTL.board);
export const peekLs = (win: string, q: string, offset = 0, side = "all", cls = "crypto") =>
  peek<LsPage | null>(lsPath(win, q, offset, side, cls), TTL.board);

/**
 * Страница доски фандинга. Первая приходит с общей выгрузкой, остальные —
 * отсюда: перекосов на крупной бирже под тысячу.
 */
export const fetchFund = (ex: string, offset = 0, limit = 20) =>
  cachedGet<{ ok?: boolean; ex?: string; rows?: FundRow[]; total?: number }>(
    `/api/fund?ex=${encodeURIComponent(ex)}&offset=${offset}&limit=${limit}`,
    TTL.board,
  );

/** Поиск монеты в досках фандинга: она на всех биржах сразу. */
export const fetchFundFind = (q: string) =>
  cachedGet<{ ok?: boolean; q?: string; rows?: FundRow[] }>(`/api/fund?q=${encodeURIComponent(q)}`, TTL.board);

/**
 * Страница столбцов ротации. Первая приходит с общей выгрузкой, остальные —
 * отсюда: монет в окне сотни, и возить их все каждому запуску незачем.
 */
export const fetchRot = (win: string, offset = 0, limit = 15, _signal?: AbortSignal) =>
  cachedGet<{ ok?: boolean; src?: RotSide[]; dst?: RotSide[]; msrc?: number; mdst?: number }>(
    `/api/rot?win=${encodeURIComponent(win)}&offset=${offset}&limit=${limit}`,
    TTL.board,
  );

/**
 * Последние сделки кошелька из рейтинга.
 *
 * Отдельным запросом, а не в общей выгрузке: история нужна тем, кто её
 * открыл, а тянуть по десять сделок на каждого из ста трейдеров при каждом
 * запуске — это сто запросов к базе ради экрана, куда заходят изредка.
 */
const dealsPath = (addr: string, venue: string, n: number) =>
  `/api/deals?addr=${encodeURIComponent(addr.toLowerCase())}&venue=${encodeURIComponent(venue)}&n=${n}`;
type DealsReply = { ok?: boolean; deals?: Deal[] };
export const fetchDeals = (addr: string, venue: string, n: number, _signal?: AbortSignal) =>
  cachedGet<DealsReply>(dealsPath(addr, venue, n), TTL.deals);
export const peekDeals = (addr: string, venue: string, n: number) =>
  peek<DealsReply | null>(dealsPath(addr, venue, n), TTL.deals);

/** Приглашения: ссылка человека и сколько друзей по ней пришло. */
export interface RefInfo {
  ok: boolean;
  code?: string;
  /** Пусто, если сервер не узнал имя бота: тогда и звать некуда. */
  link?: string;
  invited?: number;
  days?: number;
  /** Пришли, но ещё не начали пользоваться — дни за них придут позже. */
  waiting?: number;
  bonus?: number;
  /** В скольких разных днях другу нужно открыть приложение. */
  activeDays?: number;
}
const REF_TTL = 10 * 60_000;
export const fetchRef = () => cachedGet<RefInfo>("/api/ref", REF_TTL);
export const peekRef = () => peek<RefInfo | null>("/api/ref", REF_TTL);

/** Присылать ли в Telegram, что вышел новый выпуск дайджеста. */
/** Бонусы за подписку на соцсети: сколько за что дают, что уже забрано и
 *  что открыто (время, с которого идёт отсчёт до «Получить»). */
export interface BonusReply {
  ok: boolean;
  items?: { id: string; days: number }[];
  got?: Record<string, number>;
  opened?: Record<string, number>;
  /** «На проверке»: до какого времени (сек), потом сервер начислит дни. */
  pending?: Record<string, number>;
  /** Биржи: регистрация по нашей ссылке, UID проверяет владелец вручную. */
  exItems?: { id: string; days: number; name: string; link: string; code?: string; minDep?: string; gift?: string }[];
  exch?: Record<string, ExchClaim>;
  /** Каналы партнёров: подписка → через pWait секунд проверка → дни. */
  partners?: { handle: string; title: string; days: number }[];
  pclaims?: Record<string, { status: "wait" | "ok" | "left" | "cap"; checkAt: number; days: number }>;
  pMax?: number;
  pGot?: number;
  pWait?: number;
}
/** Заявка с биржи: none — не было, wait — на проверке, ok — одобрена, no — отклонена. */
export interface ExchClaim {
  status: "none" | "wait" | "ok" | "no";
  uid?: string;
  days?: number;
}
export const fetchBonus = () => call<BonusReply>("/api/bonus");

/** Закрытая вкладка владельца «Автоторговля»: реальная торговля, счета
 *  друзей, сохранённые, кандидаты и бан. Не владельцу сервер отвечает 404. */
/** Копирование спота на BSC (закрытая вкладка владельца): состояние и команды; ответ проверяется до показа. */
export const fetchBscCopy = (n: number) => call<unknown>(`/api/owner/bsccopy?n=${n}`).then(checkBscCopy);
export const bscCopyDo = (n: number, op: "start" | "stop" | "add" | "remove" | "set", body: Record<string, string | number> = {}) =>
  call<unknown>(`/api/owner/bsccopy/${op}`, { method: "POST", body: { ...body, n } }).then(checkBscCopy);

// Ответ проверяется до показа (src/lib/autotrade.ts): мусор — «нет связи», а не упавшая вкладка.
export const fetchAutotrade = () => call<AutotradeReply>("/api/owner/autotrade").then(checkAutotrade);
/** «Старт» и «Стоп» модуля: ответ — новое состояние вкладки. */
export const autotradeStart = () =>
  call<AutotradeReply>("/api/owner/autotrade/start", { method: "POST", body: {} }).then(checkAutotrade);
export const autotradeStop = () =>
  call<AutotradeReply>("/api/owner/autotrade/stop", { method: "POST", body: {} }).then(checkAutotrade);
// Портфель элитного трейдера Bitget (14–15.12.2026): свой «Старт»/«Стоп», отдельно от OKX.
export const autotradeBitget = (on: boolean) =>
  call<AutotradeReply>(`/api/owner/autotrade/bitget/${on ? "start" : "stop"}`, { method: "POST", body: {} }).then(checkAutotrade);
/** Счета друзей (владелец): ключ OKX уходит только на сервер, назад не приходит. */
export const autotradeAccount = (op: "add" | "key" | "start" | "stop" | "remove" | "start_all" | "stop_all",
                                 body: Record<string, string>) =>
  call<AutotradeReply>(`/api/owner/autotrade/accounts/${op}`, { method: "POST", body }).then(checkAutotrade);
/** Разворот друга: статистика и история его сделок (только чтение). */
export const fetchAutotradeAccount = (id: string) =>
  call<unknown>(`/api/owner/autotrade/account?id=${encodeURIComponent(id)}`).then(checkAccountDetail);
/** Разворот трейдера: всё о нём — отбор, снимок счёта, профиль Hyperliquid раз в сутки, наши сделки (только чтение). */
export const fetchAutotradeTrader = (wallet: string) =>
  call<unknown>(`/api/owner/autotrade/trader?wallet=${encodeURIComponent(wallet)}`).then(checkTraderDetail);
/** Сохранить трейдера из отобранных (только владелец): бот входит по его сигналам. */
export const autotradeKeptAdd = (wallet: string) =>
  call<AutotradeReply>("/api/owner/autotrade/kept/add", { method: "POST", body: { wallet } }).then(checkAutotrade);
/** Удалить сохранённого трейдера (только владелец): новых входов по нему нет;
 *  сохранённым снова — только если владелец снова добавит. */
export const autotradeKeptRemove = (wallet: string) =>
  call<AutotradeReply>("/api/owner/autotrade/kept/remove", { method: "POST", body: { wallet } }).then(checkAutotrade);
/** Бан кандидата (служба его больше не опрашивает и не показывает) и снятие бана — только владелец. */
export const autotradeKeptBan = (wallet: string, ban: boolean) =>
  call<AutotradeReply>(`/api/owner/autotrade/kept/${ban ? "ban" : "unban"}`, { method: "POST", body: { wallet } }).then(checkAutotrade);
export const bonusAct = (kind: string, act: "open" | "claim") =>
  call<{ ok: boolean; days?: number; error?: string; left?: number; due?: number }>(`/api/bonus/${act}`, { method: "POST", body: { kind } });
export const partnerJoin = (handle: string) =>
  call<{ ok: boolean; status?: "wait"; checkAt?: number; error?: string }>("/api/bonus/partner", { method: "POST", body: { handle } });
export const exchSubmit = (ex: string, uid: string) =>
  call<{ ok: boolean; status?: "wait"; uid?: string; error?: string }>("/api/bonus/exchange", { method: "POST", body: { ex, uid } });

/** Токен проекта: подписан ли человек на уведомление о запуске. */
export const fetchTokenState = () => call<{ ok: boolean; on?: boolean }>("/api/token-launch");
export const setTokenNotify = (on: boolean) =>
  call<{ ok: boolean; on?: boolean }>("/api/token-launch/notify", { method: "POST", body: { on } });

export const setDigestNotify = (on: boolean) =>
  call<{ ok: boolean; notify?: boolean }>("/api/digest/notify", { method: "POST", body: { on } });

/** Событие воронки продаж: сервер пишет его раз в сутки на человека. Ответ
 *  не нужен — замер не должен ничего задерживать. */
export const trackEvent = (ev: "paywall", src: string) =>
  void call<{ ok?: boolean }>("/api/ev", { method: "POST", body: { ev, src } });

/**
 * Право на забвение. Сервер удаляет те же таблицы, что команда /forgetme в
 * боте, и намеренно не возвращает свежую выгрузку: после удаления
 * возвращать нечего.
 */
export const forgetMe = () => call<MutationResult>("/api/forget", { method: "POST", body: {} });

/** История открыта — счётчик новых обнуляется. `upto` — время последнего
 *  показанного алерта: пришедший позже останется непрочитанным. */
export const markAlertsSeen = (upto: number) =>
  call<MutationResult>("/api/alerts/seen", { method: "POST", body: { upto } });

/** Куда слать алерты: в Telegram и сюда (true) или только сюда (false). */
export const setAlertMode = (tg: boolean) =>
  call<MutationResult>("/api/alerts/mode", { method: "POST", body: { tg } });

/** Справочник монет для поиска на графике: всё, что торгуется на Binance,
 *  Bybit и Hyperliquid. Меняется редко — держим шесть часов. */
const SYMBOLS_TTL = 6 * 3600_000;
export const fetchSymbols = () =>
  cachedGet<{ ok?: boolean; items?: SymbolRow[] }>("/api/symbols", SYMBOLS_TTL);
export const peekSymbols = () =>
  peek<{ ok?: boolean; items?: SymbolRow[] } | null>("/api/symbols", SYMBOLS_TTL);

/** Календарь разлоков: сервер пересчитывает цены раз в час. */
const UNLOCKS_TTL = 30 * 60_000;
/* Последний календарь лежит и на устройстве: память ответов живёт до
   закрытия приложения, и после каждого запуска экран ждал сеть с пустым
   списком. Разлоки расписаны на месяцы вперёд — вчерашний список годится,
   чтобы открыться сразу, а свежий тем временем догружается. */
const UNLOCKS_SAVED = "wt-unlocks-v1";
const UNLOCKS_SAVED_MAX_AGE = 7 * 24 * 3600_000;

export function savedUnlocks(): UnlocksReply | null {
  try {
    const raw = localStorage.getItem(UNLOCKS_SAVED);
    if (!raw) return null;
    const v = JSON.parse(raw) as UnlocksReply & { at?: number };
    if (!v?.at || !Array.isArray(v.items) || Date.now() - v.at > UNLOCKS_SAVED_MAX_AGE) return null;
    return v;
  } catch {
    return null;
  }
}

export const fetchUnlocks = () =>
  cachedGet<UnlocksReply>("/api/unlocks", UNLOCKS_TTL).then((r) => {
    if (r?.ok && r.items?.length) {
      try {
        localStorage.setItem(
          UNLOCKS_SAVED,
          JSON.stringify({ at: Date.now(), items: r.items, none: r.none, noEmit: r.noEmit, stake: r.stake, supply: r.supply, vol: r.vol, react: r.react, measured: r.measured }),
        );
      } catch {
        // место кончилось или хранилище закрыто — просто без запаса
      }
    }
    return r;
  });
export const peekUnlocks = () => peek<UnlocksReply | null>("/api/unlocks", UNLOCKS_TTL);

/** Язык хранится в той же строке users, что читает бот: выбор общий. */
export const setLangRemote = (lang: string) =>
  call<MutationResult>("/api/lang", { method: "POST", body: { lang } });

/* Дайджест. Выпуск выходит раз в сутки, поэтому список держится в памяти
   пять минут; лайки и комментарии экран меняет у себя сразу, не дожидаясь
   нового списка. */
const DIGEST_TTL = 5 * 60_000;
/* Последний список лежит и на устройстве: лента открывается сразу, свежая
   подменяет её, когда придёт. */
const DIGEST_SAVED = "wt-digest-v1";
function savedDigest(): DigestReply | null {
  const hit = readSaved<DigestReply>(DIGEST_SAVED).all;
  return hit?.v?.ok ? hit.v : null;
}
export const fetchDigest = () =>
  cachedGet<DigestReply>("/api/digest", DIGEST_TTL).then((r) => {
    if (r?.ok) writeSaved(DIGEST_SAVED, { all: { at: Date.now(), v: r } });
    return r;
  });
export const peekDigest = () => peek<DigestReply | null>("/api/digest", DIGEST_TTL) ?? savedDigest();
export const fetchDigestComments = (id: number, before = 0) =>
  call<DigestCommentsReply>(`/api/digest/comments?id=${id}${before ? `&before=${before}` : ""}`);

export const likeDigest = (id: number) =>
  call<DigestActReply>("/api/digest/like", { method: "POST", body: { id } });
/* Просмотр выпуска: шлётся один раз с телефона — какие уже отмечены, помнит
   само устройство, а сервер всё равно считает каждого человека один раз. */
const DG_SEEN = "wt-dg-seen";
export function viewDigest(id: number): Promise<DigestActReply | null> | null {
  let seen: number[] = [];
  try {
    seen = JSON.parse(localStorage.getItem(DG_SEEN) || "[]");
  } catch {
    seen = [];
  }
  if (Array.isArray(seen) && seen.includes(id)) return null;
  return call<DigestActReply>("/api/digest/view", { method: "POST", body: { id } }).then((r) => {
    if (r?.ok) {
      try {
        localStorage.setItem(DG_SEEN, JSON.stringify([id, ...(Array.isArray(seen) ? seen : [])].slice(0, 60)));
      } catch {
        // без памяти — отметим ещё раз, сервер не задвоит
      }
    }
    return r;
  });
}
export const commentDigest = (id: number, text: string, anon: boolean) =>
  call<DigestActReply>("/api/digest/comment", { method: "POST", body: { id, text, anon } });
export const translateComment = (cid: number, lang: string) =>
  call<DigestTranslation>(`/api/digest/translate?cid=${cid}&lang=${encodeURIComponent(lang)}`);
export const uncommentDigest = (cid: number, mute = false) =>
  call<DigestActReply>("/api/digest/uncomment", { method: "POST", body: { cid, mute } });

/* Карта ликвидаций: сервер пересобирает её раз в 2–30 минут (по окну), а
   на каждый запрос сводит с живой ценой. Память — на две минуты (вернуться
   к той же монете без запроса); открытый экран сам спрашивает свежую мимо
   памяти (refreshLiqMap). */
const liqPath = (sym: string, range: string) =>
  `/api/liqmap?sym=${encodeURIComponent(sym)}&range=${encodeURIComponent(range)}`;
/* Карта и список монет лежат и на устройстве: открыть экран нужно сразу, с
   прошлой картой, а свежая догружается поверх. Сервер собирает карту с
   десятков бирж, и первый расчёт бывает дольше обычных пятнадцати секунд —
   поэтому ждём до тридцати и один раз повторяем. */
const LIQ_TTL = 2 * 60_000;
const LIQ_SAVED = "wt-liqmap-v1";
const LIQ_SAVED_KEEP = 10;
const LIQ_SAVED_MAX_AGE = 3 * 24 * 3600_000;
const LIQ_COINS_SAVED = "wt-liqcoins-v1";

type Saved<T> = { at: number; v: T };

function readSaved<T>(key: string): Record<string, Saved<T>> {
  try {
    const raw = localStorage.getItem(key);
    // Запись могла испортиться («null», число): .all от null уронил бы экран.
    const v: unknown = raw ? JSON.parse(raw) : null;
    return v && typeof v === "object" ? (v as Record<string, Saved<T>>) : {};
  } catch {
    return {};
  }
}

function dropSaved(key: string): void {
  try {
    localStorage.removeItem(key);
  } catch {
    // хранилище закрыто — нечего и стирать
  }
}

function writeSaved<T>(key: string, all: Record<string, Saved<T>>): void {
  try {
    localStorage.setItem(key, JSON.stringify(all));
  } catch {
    // место кончилось или хранилище закрыто — просто без запаса
  }
}

async function callTwice<T>(path: string): Promise<T | null> {
  const first = await call<T>(path, { timeout: 30_000 });
  if (good(first)) return first;
  return call<T>(path, { timeout: 30_000 });
}

/** Последняя карта этой монеты и окна с устройства — любой свежести до трёх суток. */
export function savedLiqMap(sym: string, range: string): { at: number; v: LiqMapReply } | null {
  const all = readSaved<LiqMapReply>(LIQ_SAVED);
  const key = `${sym}|${range}`;
  const raw = all[key];
  const v = raw && Date.now() - raw.at < LIQ_SAVED_MAX_AGE ? validLiqMap(raw.v) : null;
  const hit = raw && v?.ok ? { at: raw.at, v } : null;
  if (raw && !hit) {
    // Просроченная или испорченная карта — стираем, а не храним впустую.
    delete all[key];
    if (Object.keys(all).length) writeSaved(LIQ_SAVED, all);
    else dropSaved(LIQ_SAVED);
    return null;
  }
  return hit ?? null;
}

/* Ответ сервера — через validLiqMap: подменённый, обрезанный или чужой
   ответ экран не роняет и на устройство не ложится (null — как сбой сети). */
export const fetchLiqMap = (sym: string, range: string) =>
  remember<LiqMapReply | null>(liqPath(sym, range), LIQ_TTL,
    () => callTwice<unknown>(liqPath(sym, range)).then((r) => (r == null ? null : validLiqMap(r))), good)
    .then((r) => {
      if (r?.ok) {
        const all = readSaved<LiqMapReply>(LIQ_SAVED);
        all[`${sym}|${range}`] = { at: Date.now(), v: r };
        const keys = Object.keys(all).sort((a, b) => (all[b]?.at ?? 0) - (all[a]?.at ?? 0));
        // Самочистка: не больше LIQ_SAVED_KEEP карт и ни одной старше трёх суток.
        for (const k of keys.slice(LIQ_SAVED_KEEP)) delete all[k];
        for (const k of keys) if (Date.now() - (all[k]?.at ?? 0) >= LIQ_SAVED_MAX_AGE) delete all[k];
        writeSaved(LIQ_SAVED, all);
      }
      return r;
    });
export const peekLiqMap = (sym: string, range: string) => peek<LiqMapReply | null>(liqPath(sym, range), LIQ_TTL);
/** Свежая карта мимо памяти — для самообновления открытого экрана. */
export function refreshLiqMap(sym: string, range: string): Promise<LiqMapReply | null> {
  forget(liqPath(sym, range));
  return fetchLiqMap(sym, range);
}

/* Опционы: сервер пересобирает раз в три минуты. Последний ответ по каждой
   монете лежит на устройстве — экран открывается сразу, свежий поверх. */
const optPath = (sym: string) => `/api/options?sym=${encodeURIComponent(sym)}`;
const OPT_TTL = 2 * 60_000;
const OPT_SAVED = "wt-options-v1";
const OPT_SAVED_KEEP = 4;
export function savedOptions(sym: string): { at: number; v: OptionsReply } | null {
  const hit = readSaved<OptionsReply>(OPT_SAVED)[sym];
  return hit && Date.now() - hit.at < LIQ_SAVED_MAX_AGE && hit.v?.ok ? hit : null;
}
export const fetchOptions = (sym: string) =>
  remember<OptionsReply | null>(optPath(sym), OPT_TTL, () => callTwice<OptionsReply>(optPath(sym)), good).then((r) => {
    if (r?.ok) {
      // Монет с опционами полтора десятка, ответ по каждой большой — храним
      // только последние, а не все, что когда-то открывали.
      const all = readSaved<OptionsReply>(OPT_SAVED);
      delete all[sym];
      all[sym] = { at: Date.now(), v: r };
      const keys = Object.keys(all);
      for (const k of keys.slice(0, Math.max(0, keys.length - OPT_SAVED_KEEP))) delete all[k];
      writeSaved(OPT_SAVED, all);
    }
    return r;
  });
export const peekOptions = (sym: string) => peek<OptionsReply | null>(optPath(sym), OPT_TTL);
export function refreshOptions(sym: string): Promise<OptionsReply | null> {
  forget(optPath(sym));
  return fetchOptions(sym);
}

/* Ликвидации: сервер считает раз в десять секунд, открытый экран спрашивает
   раз в пятнадцать. На устройстве не лежат — им важна свежесть. */
const liqsPath = (win: string, sym: string, min: number) =>
  `/api/liqs?win=${encodeURIComponent(win)}&sym=${encodeURIComponent(sym)}&min=${min}`;
export const fetchLiqs = (win: string, sym: string, min: number) =>
  remember<LiqsReply | null>(liqsPath(win, sym, min), 10_000, () => call<LiqsReply>(liqsPath(win, sym, min)), good);
export const peekLiqs = (win: string, sym: string, min: number) => peek<LiqsReply | null>(liqsPath(win, sym, min), 10_000);
export function refreshLiqs(win: string, sym: string, min: number): Promise<LiqsReply | null> {
  forget(liqsPath(win, sym, min));
  return fetchLiqs(win, sym, min);
}

/* История интереса и фандинга: сервер пересобирает раз в две минуты;
   последний ответ монеты и окна лежит на устройстве. */
const oihPath = (sym: string, range: string) => `/api/oihist?sym=${encodeURIComponent(sym)}&range=${encodeURIComponent(range)}`;
const OIH_SAVED = "wt-oihist-v1";
export function savedOiHist(sym: string, range: string): OiHistReply | null {
  const hit = readSaved<OiHistReply>(OIH_SAVED)[`${sym}|${range}`];
  return hit && Date.now() - hit.at < LIQ_SAVED_MAX_AGE && hit.v?.ok ? hit.v : null;
}
export const fetchOiHist = (sym: string, range: string) =>
  remember<OiHistReply | null>(oihPath(sym, range), 2 * 60_000, () => callTwice<OiHistReply>(oihPath(sym, range)), good).then((r) => {
    if (r?.ok) {
      const all = readSaved<OiHistReply>(OIH_SAVED);
      all[`${sym}|${range}`] = { at: Date.now(), v: r };
      const keys = Object.keys(all).sort((a, b) => (all[b]?.at ?? 0) - (all[a]?.at ?? 0));
      for (const k of keys.slice(LIQ_SAVED_KEEP)) delete all[k];
      writeSaved(OIH_SAVED, all);
    }
    return r;
  });
export const peekOiHist = (sym: string, range: string) => peek<OiHistReply | null>(oihPath(sym, range), 2 * 60_000);

/* Календарь: события меняются за часы — ответ живёт пять минут и лежит на устройстве. */
/* Копия на устройстве — v2: в v1 лежали события ForexFactory и Nasdaq
   (29.12.2026 убраны) — их не показываем. Копия проверяется validCal. */
const CAL_SAVED = "wt-calendar-v2";
export function savedCalendar(): CalReply | null {
  const hit = readSaved<unknown>(CAL_SAVED).all;
  const v = hit ? validCal(hit.v) : null;
  if (hit && !v) dropSaved(CAL_SAVED);
  return v;
}
/* Рынки в меню: сервер пересобирает их раз в минуту, приложение — не чаще.
   Ответ — через validMarkets: битый или чужой ответ меню не роняет (null —
   и вместо сетки остаётся прежний заголовок). Последний годный ответ лежит на
   устройстве: открытое меню показывает его сразу (с «N мин назад»), а свежий
   догружается. Копия старше MARKETS_AGE_MAX — не берётся и стирается (и
   уборкой хранилища, storage.ts). */
const MARKETS_TTL = 60_000;
const MARKETS_SAVED = "wt-markets-v1";
function savedMarkets(): MarketsReply | null {
  const hit = readSaved<unknown>(MARKETS_SAVED).all;
  // Моложе MARKETS_AGE_MAX и по времени записи на устройство, и по времени
  // самой сборки (её проверяет validMarkets).
  const at = Number(hit?.at);
  const v = hit && Number.isFinite(at) && Date.now() - at < MARKETS_AGE_MAX * 1000 ? validMarkets(hit.v) : null;
  if (hit && !v) dropSaved(MARKETS_SAVED);
  return v;
}
export const fetchMarkets = () =>
  remember<MarketsReply | null>("/api/markets", MARKETS_TTL,
    () => call<unknown>("/api/markets", { timeout: 15_000 }).then((r) => {
      const v = validMarkets(r);
      // На устройство — сам ответ сервера (он прошёл проверку): при чтении его
      // снова проверит validMarkets — и по времени сборки тоже.
      if (v) writeSaved(MARKETS_SAVED, { all: { at: Date.now(), v: r } });
      return v;
    }), (v) => v !== null);
export const peekMarkets = () => peek<MarketsReply | null>("/api/markets", MARKETS_TTL) ?? savedMarkets();
/** Дневные свечи рынков — для мини-графика при касании ячейки: один запрос
 *  на все девять пунктов, в памяти на 10 минут (столько живут цены площадок
 *  на сервере). Битый ответ — пусто, график просто не рисуется. */
const MARKETS_CANDLES_TTL = 10 * 60_000;
export const fetchMarketsCandles = () =>
  remember<MarketsCandles>("/api/markets/candles", MARKETS_CANDLES_TTL,
    () => call<unknown>("/api/markets/candles", { timeout: 15_000 }).then((r) => validCandles(r)),
    (v) => Object.keys(v).length > 0);
/** Скринер графика — рейтинг индикаторов всех монет Binance на всех
 *  таймфреймах графика: один ответ на всех, в памяти на минуту. Битый ответ —
 *  null. */
const SCREENER_TTL = 60_000;
/** tfs — таймфреймы, которые сейчас фильтруют (кроме тех, что сервер считает
 *  всегда): сервер отметит их нужными и посчитает в фоне. */
export const fetchScreener = (tfs: readonly string[] = [], fresh = false) => {
  const url = tfs.length ? `/api/screener?tf=${tfs.join(",")}` : "/api/screener";
  // Выбранные таймфреймы ещё считаются — мимо памяти: ждём новый ответ.
  if (fresh) forget(url);
  return remember<ScreenReply | null>(url, SCREENER_TTL,
    () => call<unknown>(url, { timeout: 15_000 }).then((r) => validScreener(r)),
    (v) => v !== null);
};
/** Свежие рынки мимо памяти — для самообновления открытого меню. */
export function refreshMarkets(): Promise<MarketsReply | null> {
  forget("/api/markets");
  return fetchMarkets();
}

export const fetchCalendar = () =>
  remember<CalReply | null>("/api/calendar", 5 * 60_000,
    () => callTwice<unknown>("/api/calendar").then((r) => {
      const v = validCal(r);
      if (v) writeSaved(CAL_SAVED, { all: { at: Date.now(), v } });
      return v;
    }), (v) => v !== null);
export const peekCalendar = () => peek<CalReply | null>("/api/calendar", 5 * 60_000) ?? savedCalendar();

/* Макро-глобус: источники (ОЭСР, Евростат, Всемирный банк) обновляют ряды раз
   в месяц, сервер пересобирает ответ раз в полчаса — ответ живёт полчаса и
   лежит на устройстве (проверяется validMacro). */
const MACRO_SAVED = "wt-macro-v1";
/* Копия на устройстве — не старше 30 дней и по времени записи, и по времени
   самого ответа (как у страха и жадности и доминации): месячные данные
   двухмесячной давности — уже не «сейчас». */
export const MACRO_SAVED_MAX_MS = 30 * 24 * 3600_000;
export function savedMacro(): MacroReply | null {
  const hit = readSaved<unknown>(MACRO_SAVED).all;
  const v = hit && Date.now() - hit.at < MACRO_SAVED_MAX_MS ? validMacro(hit.v) : null;
  const ok = v && Date.now() - v.at * 1000 < MACRO_SAVED_MAX_MS ? v : null;
  if (hit && !ok) dropSaved(MACRO_SAVED);
  return ok;
}
export const fetchMacro = () =>
  remember<MacroReply | null>("/api/macro", 30 * 60_000,
    () => callTwice<unknown>("/api/macro").then((r) => {
      const v = validMacro(r);
      if (v) writeSaved(MACRO_SAVED, { all: { at: Date.now(), v } });
      return v;
    }), (v) => v !== null);
export const peekMacro = () => peek<MacroReply | null>("/api/macro", 30 * 60_000) ?? savedMacro();

/* Страх и жадность: индекс выходит раз в сутки — ответ живёт полчаса (как на
   сервере) и лежит на устройстве: экран открывается сразу, свежий
   догружается поверх. В память и на устройство — только проверенная копия
   (validFng): прежний ответ с ценой Binance (wt-fng-v1) экран не берёт. */
const FNG_SAVED = "wt-fng-v2";
function savedFng(): FngReply | null {
  const hit = readSaved<unknown>(FNG_SAVED).all;
  const v = hit && Date.now() - hit.at < FNG_SAVED_MAX_MS ? validFng(hit.v) : null;
  // Просроченная или негодная копия больше не пригодится — не держим её на устройстве.
  if (hit && !v) dropSaved(FNG_SAVED);
  return v;
}
/* Вторая попытка — и когда ответ пришёл, но не прошёл проверку (обрезан в пути). */
const fngOnce = () => call<unknown>("/api/fng", { timeout: 30_000 }).then((r) => validFng(r));
/* Ответ без сегодняшней цены (сервер ещё не получил её) в памяти не держим:
   следующий заход спрашивает сервер снова (тот же ответ — «304», дёшево) и
   берёт цену, как только она появилась, а не через полчаса. */
const fngKeep = (v: FngReply | null) => (v ? (v.days[v.days.length - 1]?.[2] ?? 0) : 0) > 0;
export const fetchFng = () =>
  remember<FngReply | null>("/api/fng", FNG_TTL_MS, () =>
    fngOnce().then((r) => r ?? fngOnce()).then((v) => {
      if (v) writeSaved(FNG_SAVED, { all: { at: Date.now(), v } });
      return v;
    }), fngKeep);
export const peekFng = () => peek<FngReply | null>("/api/fng", FNG_TTL_MS) ?? savedFng();

/* Альтсезон и сила биткоина: данные меняются за часы, ответ живёт час и
   лежит на устройстве. В память и на устройство — только проверенная копия
   (validDom): старый ответ с долями CoinMarketCap экран не роняет. Сервер
   ещё собирает цены после первого запуска — «building», экран так и скажет. */
const DOM_SAVED = "wt-dom-v2";
function savedDom(): DomReply | null {
  const hit = readSaved<unknown>(DOM_SAVED).all;
  const v = hit && Date.now() - hit.at < 30 * 24 * 3600_000 ? validDom(hit.v) : null;
  // Просроченная или негодная копия больше не пригодится — не держим её на устройстве.
  if (hit && !v) dropSaved(DOM_SAVED);
  return v;
}
export const fetchDom = () =>
  remember<DomReply | "building" | null>("/api/dom", DOM_TTL_MS, () =>
    callTwice<unknown>("/api/dom").then((r) => {
      const v = validDom(r);
      if (v) writeSaved(DOM_SAVED, { all: { at: Date.now(), v } });
      return v ?? (r && typeof r === "object" && (r as { error?: unknown }).error === "building" ? "building" : null);
    }), (v) => v !== null && v !== "building");
export const peekDom = () => {
  const hit = peek<DomReply | "building" | null>("/api/dom", DOM_TTL_MS);
  return hit && hit !== "building" ? hit : savedDom();
};

/* Доминация: официальный API CoinMarketCap через сервер (wt_mcap.py). Ответ
   живёт час и лежит на устройстве; в память и на устройство — только
   проверенная копия (validMcap). Нет ключа на сервере — null, блока нет. */
const MCAP_SAVED = "wt-mcap-v1";
function savedMcap(): McapReply | null {
  const hit = readSaved<unknown>(MCAP_SAVED).all;
  // Копия моложе MCAP_MAX_AGE и по времени записи на устройство, и по времени
  // самого ответа (сервер мог отдать ответ, которому уже двое суток).
  const v = hit && Date.now() - hit.at < MCAP_MAX_AGE * 1000 ? validMcap(hit.v) : null;
  const ok = v && Date.now() / 1000 - v.at < MCAP_MAX_AGE ? v : null;
  if (hit && !ok) dropSaved(MCAP_SAVED);
  return ok;
}
export const fetchMcap = () =>
  remember<McapReply | null>("/api/mcap", MCAP_TTL_MS, () =>
    callTwice<unknown>("/api/mcap").then((r) => {
      const v = validMcap(r);
      // На устройство — сам ответ сервера (он прошёл проверку): при чтении
      // его снова проверит validMcap, а её вывод (altNs вместо alt_ns) она
      // уже не узнала бы — и копия теряла бы долю стейблкоинов.
      if (v) writeSaved(MCAP_SAVED, { all: { at: Date.now(), v: r } });
      return v;
    }), (v) => v !== null);
export const peekMcap = () => peek<McapReply | null>("/api/mcap", MCAP_TTL_MS) ?? savedMcap();

/* ETF и крупные держатели: фонды отчитываются раз в сутки — ответ живёт час
   (как на сервере) и лежит на устройстве. В память и на устройство — только
   проверенная копия (validEtf): подменённый или старый ответ экран не роняет. */
const ETF_SAVED = "wt-etf-v1";
function savedEtf(): EtfReply | null {
  const hit = readSaved<unknown>(ETF_SAVED).all;
  // Время копии — только число: строка «9e15» после вычитания дала бы
  // отрицательный возраст, и копия любой давности считалась бы свежей.
  return hit && typeof hit.at === "number" && Date.now() - hit.at < 30 * 24 * 3600_000 ? validEtf(hit.v) : null;
}
export const fetchEtf = () =>
  remember<EtfReply | null>("/api/etf", ETF_TTL_MS, () =>
    callTwice<unknown>("/api/etf").then((r) => {
      const v = validEtf(r);
      // На устройство — только свежий проверенный ответ.
      if (v) writeSaved(ETF_SAVED, { all: { at: Date.now(), v } });
      return v;
    }), good);
export const peekEtf = () => peek<EtfReply | null>("/api/etf", ETF_TTL_MS) ?? savedEtf();
/** Итоги дня ETF в Telegram: включены ли. */
export type EtfWatchReply = { ok: boolean; on?: boolean; error?: string };
export const etfWatch = () => call<EtfWatchReply>("/api/etfwatch");
export const etfWatchSet = (on: boolean, lang: string) =>
  call<EtfWatchReply>("/api/etfwatch", { method: "POST", body: { on, lang } });

/* Халвинг: блок раз в десять минут — ответ живёт пять, последний лежит на
   устройстве, и отсчёт в меню виден сразу, даже без сети. */
const HALVING_SAVED = "wt-halving-v1";
function savedHalving(): HalvingReply | null {
  const hit = readSaved<HalvingReply>(HALVING_SAVED).all;
  // Запас старше месяца, битый или с прошедшим халвингом не показываем:
  // отсчёт нарисовал бы «Халвинг наступает» до ответа сервера.
  if (!hit || typeof hit.at !== "number" || !validHalving(hit.v) || Date.now() - hit.at > 30 * 24 * 3600_000) return null;
  if (hit.v.eta && hit.v.eta * 1000 < Date.now()) return null;
  return pickHalving(hit.v);
}
export const fetchHalving = () =>
  remember<HalvingReply | null>("/api/halving", HALVING_TTL_MS, () =>
    call<HalvingReply>("/api/halving", { timeout: 12_000 }).then((r) => {
      if (!validHalving(r)) return null;
      // Поправку на часы считаем по свежему ответу, пока задержка — секунды.
      const v = { ...pickHalving(r), skew: clockSkew(r.now, Date.now() / 1000) };
      // На устройство — только свежий ответ, а не тот же из памяти при каждом повторе.
      writeSaved(HALVING_SAVED, { all: { at: Date.now(), v } });
      return v;
    }), good);
export const peekHalving = () => peek<HalvingReply | null>("/api/halving", HALVING_TTL_MS) ?? savedHalving();

/** Все монеты с фьючерсами — список раз в час; последний лежит на устройстве. */
function savedLiqCoins(): LiqCoinsReply | null {
  const hit = readSaved<LiqCoinsReply>(LIQ_COINS_SAVED).all;
  return hit && Date.now() - hit.at < 7 * 24 * 3600_000 && hit.v?.coins?.length ? hit.v : null;
}
export const fetchLiqCoins = () =>
  remember<LiqCoinsReply | null>("/api/liqcoins", 60 * 60_000, () => callTwice<LiqCoinsReply>("/api/liqcoins"), good)
    .then((r) => {
      if (r?.ok && r.coins.length) writeSaved(LIQ_COINS_SAVED, { all: { at: Date.now(), v: r } });
      return r;
    });
export const peekLiqCoins = () => peek<LiqCoinsReply | null>("/api/liqcoins", 60 * 60_000) ?? savedLiqCoins();

/* Потоки бирж BTC и BSC и рейтинг BTC. Сканеры пишут блоки раз в минуты,
   поэтому ответ живёт минуту (рейтинг — две), а после этого не пропадает:
   экран сразу показывает последний ответ — из памяти или с устройства, — а
   новый тихо подменяет его, когда придёт. Скелет — только при самом первом
   открытии, когда на устройстве ещё ничего нет. */
const BTC_TTL = 60_000;
const EX_SAVED = "wt-exflows-v1";
const EX_SAVED_KEEP = 24;
const EX_SAVED_MAX_AGE = 3 * 24 * 3600_000;

/** Где лежат запасы на устройстве: ключ хранилища и сколько ответов держать. */
interface ExStore { key: string; keep: number }
const EX_STORE: ExStore = { key: EX_SAVED, keep: EX_SAVED_KEEP };
/* Карточки кошельков — отдельно: их открывают десятками, и они не должны
   вытеснять с устройства потоки бирж и рейтинг. */
const WALLET_STORE: ExStore = { key: "wt-btcw-v1", keep: 12 };

/** Последний ответ с устройства (не старше трёх суток). */
function exSaved<T extends { ok?: boolean }>(path: string, st: ExStore = EX_STORE): T | undefined {
  const hit = readSaved<T>(st.key)[path];
  return hit && hit.v?.ok && Date.now() - hit.at < EX_SAVED_MAX_AGE ? hit.v : undefined;
}

/** Запрос с запасом: годный ответ ложится и на устройство. */
/* Списки биткоина за неделю и месяц сервер собирает секунды; первый запрос
   окна после перезапуска ждёт сборки. 15 секунд не хватало — экран писал
   «пока пусто», хотя данные были. */
const EX_TIMEOUT = 30_000;

function exGet<T extends { ok?: boolean }>(path: string, ttl: number, st: ExStore = EX_STORE): Promise<T | null> {
  // Ответ из памяти на устройство заново не пишем: он там уже лежит.
  const had = peek<T | null>(path, ttl) !== undefined;
  return cachedGet<T>(path, ttl, EX_TIMEOUT).then((r) => {
    if (r?.ok && !had) {
      const all = readSaved<T>(st.key);
      delete all[path];
      all[path] = { at: Date.now(), v: r };
      /* Поток бирж BSC за пять окон — до мегабайта. Не влезло в хранилище —
         оставляем самые свежие ответы, а не теряем все. */
      for (let keep = st.keep; keep >= 1; keep = Math.floor(keep / 2)) {
        const ks = Object.keys(all);
        for (const k of ks.slice(0, Math.max(0, ks.length - keep))) delete all[k];
        try {
          localStorage.setItem(st.key, JSON.stringify(all));
          break;
        } catch {
          // мало места — пробуем меньше
        }
      }
    }
    return r;
  });
}

/** Что показать сразу: свежий ответ, иначе последний из памяти, иначе с устройства. */
function exPeek<T extends { ok?: boolean }>(path: string, ttl: number, st: ExStore = EX_STORE): T | undefined {
  const fresh = peek<T | null>(path, ttl);
  if (fresh?.ok) return fresh;
  const old = peekAny<T | null>(path);
  return old?.ok ? old : exSaved<T>(path, st);
}

export const fetchBtcFlow = () => exGet<BtcFlowReply>("/api/btc/flow", BTC_TTL);
export const peekBtcFlow = () => exPeek<BtcFlowReply>("/api/btc/flow", BTC_TTL);

/** Поток бирж BSC — переводы на биржи и с бирж по всей сети (не DEX). */
export const fetchBscExFlow = () => exGet<BscExFlowReply>("/api/bsc/exflow", BTC_TTL);
export const peekBscExFlow = () => exPeek<BscExFlowReply>("/api/bsc/exflow", BTC_TTL);

const btcBigPath = (win: string, side: string, min: number, ex = "") =>
  `/api/btc/big?win=${encodeURIComponent(win)}&side=${encodeURIComponent(side)}&min=${min}${ex ? `&ex=${encodeURIComponent(ex)}` : ""}`;
export const fetchBtcBig = (win: string, side: string, min: number, ex = "") =>
  exGet<BtcBigReply>(btcBigPath(win, side, min, ex), BTC_TTL);
export const peekBtcBig = (win: string, side: string, min: number, ex = "") =>
  exPeek<BtcBigReply>(btcBigPath(win, side, min, ex), BTC_TTL);

const btcRankPath = (win: string) => `/api/btc/rank?win=${encodeURIComponent(win)}`;
export const fetchBtcRank = (win: string) => exGet<BtcRankReply>(btcRankPath(win), 2 * BTC_TTL);
export const peekBtcRank = (win: string) => exPeek<BtcRankReply>(btcRankPath(win), 2 * BTC_TTL);

const btcWalletPath = (addr: string) => `/api/btc/wallet?addr=${encodeURIComponent(addr)}`;
export const fetchBtcWallet = (addr: string) => exGet<BtcWalletReply>(btcWalletPath(addr), BTC_TTL, WALLET_STORE);
export const peekBtcWallet = (addr: string) => exPeek<BtcWalletReply>(btcWalletPath(addr), BTC_TTL, WALLET_STORE);

/* ── Свой график: ликвидации и сделки китов на свечах, алерты по цене ── */

export interface ChartLiqsReply {
  ok: boolean;
  step?: number;
  /** [начало свечи, сек; ликвидировано лонгов $; шортов $; событий]. */
  rows?: [number, number, number, number][];
}
export interface ChartWhale {
  t: number;
  px: number;
  usd: number;
  buy: boolean;
  open: boolean;
  w: string;
}
export interface ChartWhalesReply {
  ok: boolean;
  rows?: ChartWhale[];
  min?: number;
}
export interface PxAlert {
  id: number;
  sym: string;
  price: number;
  /** 1 — ждём роста до цены, −1 — падения. */
  dir: number;
  note: string;
  at: number;
  /** Когда сработал (сек), 0 — ещё ждёт. */
  fired: number;
  fpx: number;
  /** h — горизонталь, l — наклонная линия (уровень на сейчас — в price). */
  kind?: "h" | "l";
}
export interface PxAlertReply {
  ok: boolean;
  error?: string;
  id?: number;
  dir?: number;
  max?: number;
  items?: PxAlert[];
}

export const fetchChartLiqs = (sym: string, step: number) =>
  remember<ChartLiqsReply | null>(`/api/chart/liqs?sym=${encodeURIComponent(sym)}&step=${step}`, 30_000,
    () => call<ChartLiqsReply>(`/api/chart/liqs?sym=${encodeURIComponent(sym)}&step=${step}`), (r) => !!r?.ok);
export const fetchChartWhales = (coin: string) =>
  remember<ChartWhalesReply | null>(`/api/chart/whales?coin=${encodeURIComponent(coin)}`, 120_000,
    () => call<ChartWhalesReply>(`/api/chart/whales?coin=${encodeURIComponent(coin)}`), (r) => !!r?.ok);
export const pxAlertList = () => call<PxAlertReply>("/api/pxalert/list");
/** Уровень алерта: горизонталь — цена, наклонная линия — две точки (мс, цена). */
export type PxLevel = { price: number } | { line: { t1: number; p1: number; t2: number; p2: number; log: boolean } };
export const pxAlertAdd = (sym: string, level: PxLevel, lang: string, note = "") =>
  call<PxAlertReply>("/api/pxalert/add", { method: "POST", body: { sym, ...level, lang, note } });
export const pxAlertMove = (id: number, level: PxLevel) =>
  call<PxAlertReply>("/api/pxalert/move", { method: "POST", body: { id, ...level } });

/* Рисунки и настройки графика на сервере — одни на всех устройствах. */
export interface ChartStateReply {
  ok: boolean;
  draw?: { list: unknown[]; at: number } | null;
  prefs?: { v: Record<string, unknown>; at: number } | null;
}
export const chartStateGet = (sym: string) => call<ChartStateReply>(`/api/chart/state?sym=${encodeURIComponent(sym)}`);
export const chartStatePut = (body: { sym: string; list: unknown[]; at: number } | { prefs: unknown; at: number }) =>
  call<{ ok: boolean; error?: string }>("/api/chart/state", { method: "POST", body });
export const pxAlertDel = (id: number) => call<PxAlertReply>("/api/pxalert/del", { method: "POST", body: { id } });

/** Снимок графика — бот присылает его человеку в чат. */
export const chartSnap = (png: string, title: string) =>
  call<{ ok: boolean; error?: string }>("/api/chart/snap", { method: "POST", body: { png, title }, timeout: 75_000 });
