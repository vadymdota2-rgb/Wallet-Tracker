/**
 * Формы ответов whale_api.py. Списаны с самого сервера, а не угаданы:
 * bootstrap() и loaders в whale_api.py — единственный источник правды.
 *
 * Поля, которые сервер отдаёт готовой русской строкой (`t`, `side`, `act`),
 * помечены как `ServerText`. Показывать их напрямую нельзя: приложение
 * говорит на шестнадцати языках. Их разбирает lib/labels.ts.
 */

import type { FundRow } from "./fund";

/** Строка, собранная сервером по-русски. Только через lib/labels.ts. */
export type ServerText = string;

export type Venue = "spot" | "perp";

export interface Position {
  sym: string;
  long: boolean;
  lev: number;
  size: number;
  entry: number;
  now: number;
  margin: number;
  liq: number;
  pnl: number;
  pct: number;
  funding: number;
  isolated: boolean;
}

/** Счёт на Hyperliquid — из того же ответа, что и позиции (без нового
 *  запроса к бирже): маржа в работе, свободно для вывода, объём позиций,
 *  поддерживающая маржа. */
export interface Account {
  equity: number;
  margin: number;
  free: number;
  ntl: number;
  maint: number;
}

/** Результат закрытых сделок за окно — из базы Wallet Tracker (как доска
 *  рейтинга): итог, сделки, винрейт, профит-фактор, просадка и кривая по
 *  дням `[конец дня, накоплено]`. */
export interface PerfWindow {
  pnl: number;
  trades: number;
  wins: number;
  win: number;
  pf: number | null;
  avg_w: number;
  avg_l: number;
  best: number;
  worst: number;
  dd: number;
  pts: [number, number][];
}
export type Perf = Partial<Record<"7" | "30", PerfWindow>>;

/** Покупки и продажи кошелька на BSC за days дней: $ и число сделок. */
export interface SpotFlow {
  buy: number;
  sell: number;
  nb: number;
  ns: number;
  days: number;
}

export interface Equity {
  total: number;
  spot: number;
  perp: number;
  hip3: number;
  vaults: number;
}

export interface Wallet {
  id: string;
  name: string;
  addr: string;
  short: string;
  primary: boolean;
  score: number;
  bal: number;
  trades: number;
  win: number;
  pf: number;
  net: number;
  dd: number;
  spot: string;
  perp: string;
  d1: number;
  equity: Equity;
  /** Торгует ли кошелёк на Hyperliquid — по базе сделок, без похода в сеть. */
  hlActive?: boolean;
  /** Покупки на BSC, ещё не проданные. Приходят вместе с позициями.
   *  Не `spot` — так уже названо место кошелька в спотовом рейтинге. */
  holds?: SpotHold[];
  pos: Position[];
  /** Счёт Hyperliquid и результат сделок — приходят с открытием кошелька. */
  acct?: Account | null;
  perf?: Perf;
  /** BSC: результат продаж и поток покупок и продаж — из базы Wallet Tracker. */
  sperf?: Perf;
  sflow?: SpotFlow | null;
  /** Кошелёк биткоина: позиций и сделок BSC у него нет, свой экран. */
  chain?: "btc";
  /** Адрес как пишется: `addr` строчными, а base58 без регистра не найти. */
  btc?: string;
}

export interface Me {
  plan: "free" | "premium";
  limit: number;
  threshold: number;
  alertsToday: number;
  alerts30d: number;
  premUntil: number;
  /** Сервисный аккаунт бота: подписка навсегда, лимита кошельков нет. */
  service?: boolean;
  /** Идёт пробная неделя: премиум есть, платежей ещё не было. */
  trial?: boolean;
  /** Алерты приходят и в Telegram (true) или только в приложение (false). */
  alertTg?: boolean;
  /** Алертов с последнего открытия истории. */
  unread?: number;
  /** Владелец бота: только ему — закрытая вкладка «Автоторговля». Сервер
   *  кладёт поле лишь владельцу и сам же проверяет его на каждом запросе. */
  owner?: boolean;
}

export interface FlowCoin {
  sym: string;
  token?: string;
  addr?: string;
  /** Кандидаты логотипа. */
  icon?: string[];
  /** Хвост адреса — дописывается, когда тикер в списке не один. */
  tag?: string;
  net: number;
  buy: number;
  sell: number;
  w: number;
  top: number;
  c1: number;
  c6: number;
  c24: number;
  sp: number[];
}

export interface FlowWindow {
  net: number;
  coins: number;
  buy: number;
  sell: number;
  /** Сколько монет окна в притоке и сколько в оттоке. */
  up: number;
  dn: number;
  /** Накопленный поток по всему рынку за окно — линия тренда. */
  tr: number[];
  rows: FlowCoin[];
}

/** Какие монеты показывать: все, только приток или только отток. */
export type FlowSide = "all" | "in" | "out";

/**
 * Строка поиска по потоку. Те же поля, что у FlowCoin, но без показателей,
 * которые считаются только для выгрузки.
 */
export type FlowRow = Omit<FlowCoin, "top" | "c1" | "c6" | "c24">;

/** Ключи окна: часы. Сервер отдаёт "1" | "6" | "24" | "168" | "720". */
export type Flow = Record<string, FlowWindow | undefined>;

/** Монета в разделе «Лонг / Шорт»: сколько денег зашло в каждую сторону. */
/** Крипта или «не крипта» — акции и золото с рынков HIP-3. */
export type CoinClass = "crypto" | "rwa";

export interface LsRow {
  sym: string;
  cls?: CoinClass;
  /** Кандидаты логотипа от сервера — по полному имени инструмента. */
  icon?: string[];
  /** Имя инструмента так, как его пишет биржа: «xyz:SP500». Копируется. */
  full?: string;
  long: number;
  short: number;
  net: number;
  /** Доля денег в лонге, в процентах. */
  pct: number;
  w: number;
}

export interface LsTotals {
  long: number;
  short: number;
  net: number;
  pct: number;
  coins: number;
  rows: LsRow[];
}

/** Итог по окну целиком плюс отдельно по каждому классу инструментов. */
export interface LsWindow extends LsTotals {
  crypto?: LsTotals;
  rwa?: LsTotals;
}

export type Ls = Record<string, LsWindow | undefined>;

/** Покупка на BSC, ещё не проданная полностью. */
export interface SpotHold {
  token: string;
  sym: string;
  /** Кандидаты логотипа от сервера — по адресу токена, а не по тикеру. */
  icon?: string[];
  /** Сколько вложено в то, что осталось на руках. */
  cost: number;
  value: number;
  pnl: number;
  pct: number;
  entry: number;
  price: number;
  buys: number;
  /** Продано больше, чем мы видели купленным: часть истории до наблюдения. */
  partial?: boolean;
  /** Секунды эпохи: первая покупка того, что ещё держит. */
  since: number;
}

/** Ответ /api/token: почасовые цены токена, пары [секунды, цена]. */
export interface TokenHist {
  ok: boolean;
  addr?: string;
  hist?: [number, number][];
}

/** Ответ /api/wallet: позиции и остаток одного кошелька. */
export interface WalletLive {
  ok: boolean;
  addr?: string;
  pos?: Position[];
  holds?: SpotHold[];
  equity?: Equity;
  bal?: number;
  d1?: number;
  acct?: Account | null;
  perf?: Perf;
  sperf?: Perf;
  sflow?: SpotFlow | null;
  error?: string;
}

export interface Trader {
  a: string;
  pnl: number;
  roi: number;
  win: number;
  tr: number;
  dd: number;
  days: number;
  /** Средний срок удержания в секундах. */
  hold?: number | null;
  lev?: number | null;
  /** Сколько дней кошелёк держится в топе площадки. */
  top?: number | null;
}

export type RankKind = "pnl" | "roi" | "win" | "act";
export type RankTable = Record<RankKind, Trader[]>;

/** Одна завершённая сделка из истории кошелька. */
export interface Deal {
  /** Тикер монеты. */
  sym: string;
  /** Кандидаты логотипа, по убыванию доверия. */
  icon?: string[];
  /** Объём закрытия в долларах. */
  v: number;
  /** Цена входа. Нет знаков после запятой у токена — нет и цены. */
  buy?: number | null;
  /** Цена выхода. */
  sell?: number | null;
  /** Результат в долларах. */
  pnl: number;
  /** Фьючерсы: доходность от маржи. У спота знаменатель недостоверен. */
  roi?: number | null;
  /** Фьючерсы: закрывали лонг. `null` — переворот, сторона неизвестна. */
  long?: boolean | null;
  /** Фьючерсы: позицию вынесло по ликвидации. */
  liq?: boolean;
  lev?: number | null;
  /** Секунды. */
  ts: number;
}
export interface Rank {
  spot: RankTable;
  perp: RankTable;
  /** Рейтинг по окнам: "30" | "90" | "180" | "365". */
  wins?: Record<string, { spot: RankTable; perp: RankTable } | undefined>;
}

export interface TradeRow {
  sym: string;
  v: number;
  side: ServerText;
  /** Покупка или продажа — у спота. Слово из `side` переводится, а флаг нет. */
  buy?: boolean;
  /** Полный адрес кошелька: по сокращённому `w` подписаться нельзя. */
  wa?: string;
  /** Крипта или акции с металлами — считает сервер, у него карта площадок. */
  cls?: CoinClass;
  /** Лонг или шорт — у позиций. Подпись переводится, флаг нет. */
  long?: boolean;
  /** Кандидаты логотипа от сервера: он знает полное имя инструмента. */
  icon?: string[];
  w: string;
  t: ServerText;
}
export interface Trades {
  spot: TradeRow[];
  perp: TradeRow[];

}

export interface FeedRow {
  t: ServerText;
  sym: string;
  w: string;
  act: ServerText;
  v: number;
  up: boolean;
}

/** Строка фандинга: монета на конкретной бирже (договор — lib/fund.ts). */
export type { FundRow };

/** Первые страницы досок фандинга по биржам. */
export type Fund = Record<string, FundRow[] | undefined>;
/** Сколько перекосов на каждой бирже всего — по ним считаются страницы. */
export type FundN = Record<string, number | undefined>;

/** Монета в столбце «откуда» или «куда»: сколько из неё вышло или в неё зашло. */
export interface RotSide {
  sym: string;
  usd: number;
  /** Главный контракт тикера: по нему логотип и экран монеты. */
  token?: string;
  icon?: string[];
}

/**
 * Ротация за окно. Суммы считает сервер по всем парам «продал одно — купил
 * другое», а не по тем монетам, что доехали: в выгрузке лежат верхние
 * шестьдесят, и сложить по ним итог значило бы назвать частью целое.
 */
export interface RotSum {
  /** Сколько всего переложено из монеты в монету. */
  usd: number;
  /** Сколько всего переходов монета → монета. */
  pairs: number;
  /** Сколько кошельков так делали. */
  w: number;
  /** Из каких монет деньги уходили. */
  src: RotSide[];
  /** В какие приходили. */
  dst: RotSide[];
  /**
   * Сколько монет в столбце. Это же число — подпись в заголовке и число
   * страниц: сколько написано, столько и листается.
   */
  msrc?: number;
  mdst?: number;
}
export type RotSums = Record<string, RotSum | undefined>;

interface CoinHolder {
  w: string;
  v: number;
  t: ServerText;
}

export interface Coin {
  price: number;
  /* Изменения цены: null — «неизвестно», а не «ноль процентов». Истории у
     монеты может не быть вовсе — биржа не ответила, монета только
     появилась, — и ноль на экране читался бы как «цена не двигалась».
     Рядом с графиком, где за сутки восемь процентов, это видно сразу. */
  chg: number | null;
  entry: number;
  hist: number[];
  hists: Record<string, number[] | undefined>;
  real: boolean;
  addr: string;
  /** Список кандидатов на логотип по убыванию доверия. */
  icon: string[] | string;
  spark: number[];
  c1: number | null;
  c6: number | null;
  c24: number | null;
  net: number;
  buy: number;
  sell: number;
  w: number;
  who: CoinHolder[];
}

export type Coins = Record<string, Coin | undefined>;

/** Монета из справочника для поиска на графике. */
export interface SymbolRow {
  /** Тикер, как его ищут: BTC, DOT, NVDA. */
  s: string;
  /** Где торгуется: binance, bybit, hl. */
  v: string[];
  /** Что открывать, если не тикер: xyz:NVDA для акций HIP-3. */
  t?: string;
  /** rwa — акции, индексы, металлы. */
  c?: string;
}

export interface AlertRow {
  t: ServerText;
  sym: string;
  name: string;
  side: string;
  notional: number;
  /** Номер доставки — ключ строки. */
  id?: number;
  /** Когда пришёл, мс. */
  ts?: number;
  /** Текст алерта как в чате, без разметки. */
  text?: string;
  /** Уходил ли в Telegram: false — «только в приложении». */
  tg?: boolean;
  /** Тот же алерт полями — из них рисуется карточка. Нет у старых алертов. */
  d?: AlertCardData;
}

/** Алерт полями, как его пишет бот (alerts.data). Деньги — в долларах. */
export interface AlertCardData {
  v: number;
  k: "bsc" | "btc" | "hl";
  /** Действие: buy, sell, transfer, add_liq… у BSC; buy, sell, in, out у
   *  биткоина; ключ направления (hl_open_long…) у Hyperliquid. */
  a: string;
  /** Адрес кошелька и его имя в списке человека. */
  w?: string;
  n?: string;
  sym: string;
  usd: number;
  qty?: number;
  px?: number;
  tx?: string;
  /** Контракт токена BSC. */
  ca?: string;
  /** Что отдал за покупку или получил за продажу. */
  cq?: number;
  cs?: string;
  avg?: number;
  pnl?: number;
  pnlPct?: number;
  prior?: { px: number; ago: number; chg: number };
  /** Биткоин: сколько транзакций склеено и биржа на той стороне. */
  txs?: number;
  ex?: string;
  /** Hyperliquid: плечо, позиция, маржа, ликвидация, счёт. */
  lev?: number;
  iso?: boolean;
  fills?: number;
  pos?: number;
  margin?: number;
  liq?: number;
  closed?: boolean;
  acct?: number;
}

/** Чем и почём продаётся подписка — числа приходят с сервера. */
export interface PayInfo {
  stars: number;
  usdt: number;
  /** Настроен ли кошелёк: без него кнопку USDT показывать нечестно. */
  ton: boolean;
  days: number;
  /** Тарифы: месяц и год со скидкой, оба разовые — без автопродления. */
  plans?: Partial<Record<"m" | "y", { stars: number; usdt: number; days: number }>>;
  /** Вводная цена первого месяца — только если сейчас доступна, со сроком. */
  intro?: { stars: number; days: number; until: number };
  /** Ссылка на мини-приложение бота: сюда кошелёк вернёт после подписи. */
  app?: string;
}

export interface Bootstrap {
  ok: boolean;
  live: boolean;
  me?: Me;
  wallets?: Wallet[];
  feed?: FeedRow[];
  alerts?: AlertRow[];
  flow?: Flow;
  ls?: Ls;
  rank?: Rank;
  trades?: Trades;
  fund?: Fund;
  fundN?: FundN;
  rotSum?: RotSums;
  coins?: Coins;
  marketFeed?: FeedRow[];
  pay?: PayInfo;
  /** Список кусков, которые сервер не успел собрать. */
  partial?: string[];
  /** Первое открытие приложения — неделя премиума в подарок. */
  gift?: { days: number };
  cachedAt?: number;
  error?: string;
}

export interface MutationResult {
  ok: boolean;
  error?: string;
  limit?: number;
}

/** Кому выходят монеты разлока. */
export type UnlockWho = "team" | "investors" | "treasury" | "community" | "foundation" | "mixed" | "emission";

/** Один день разлока монеты: все выдачи этого дня вместе. */
export interface UnlockEvent {
  sym: string;
  name: string;
  /** Полночь UTC дня разлока, в секундах. */
  ts: number;
  tokens: number;
  /** cliff — разовая крупная выдача, monthly — очередная из помесячных. */
  kind: "cliff" | "monthly";
  who: Partial<Record<UnlockWho, number>>;
  /** Документация проекта с условиями вестинга. */
  src: string;
  /** Объём — оценка по открытым сводкам, а не условие из документов. */
  est?: boolean;
  /** Монеты в обороте накануне разлока, по расчёту сервера. */
  circ?: number | null;
  price: number | null;
  usd: number | null;
  /** Доля от монет в обороте, %. */
  pct: number | null;
  mcap: number | null;
}

/** Почему монеты нет в календаре: done — выдавать нечего, burn — сжигание
 *  перекрывает выпуск, undated — выдачи без дат, nodata — надёжного графика нет,
 *  pegged — стейблкоин или токенизированный актив, выпуск под спрос. */
export type UnlockSkip = "done" | "burn" | "undated" | "nodata" | "pegged";
/** Почему у монеты календаря нет эмиссии: fixed — выпуск создан сразу,
 *  notyet — предусмотрена, но не запущена. */
export type UnlockNoEmit = "fixed" | "notyet";

/** Ответ /api/unlocks целиком. */
export interface UnlocksReply {
  ok?: boolean;
  items?: UnlockEvent[];
  none?: Record<string, UnlockSkip>;
  noEmit?: Record<string, UnlockNoEmit>;
  /** В стейкинге: монет, % оборота, дата снимка; null — стейкинга у монеты
   *  нет. Монеты нет в словаре — данных нет. */
  stake?: Record<string, UnlockStake | null>;
  /** Выпуск монеты: t — всего создано (0 — нет долей без графика),
   *  m — потолок (0 — нет или неизвестен). */
  supply?: Record<string, { t: number; m: number }>;
  /** Суточный объём спотовых торгов по всем биржам, $. */
  vol?: Record<string, number>;
  /** Прошлые разлоки: n — сколько, med — медиана изменения цены за неделю, %,
   *  down — сколько раз падала, btc — медиана против BTC, %. */
  react?: Record<string, { n: number; med: number; down: number; btc: number | null }>;
  /** Эмиссия по факту сети: d — дней измерения, r — прирост в месяц
   *  (отрицательный — сжигание больше выпуска). */
  measured?: Record<string, { d: number; r: number }>;
}

export interface UnlockStake {
  n: number;
  p: number | null;
  at: string;
  /** От чего доля: оборота или всего выпуска. */
  of?: "circ" | "supply";
  /** Доходность стейкинга, % в год; нет поля — неизвестна. */
  y?: number;
}

/* --- Дайджест ------------------------------------------------------------ */

/** Строка раздела дайджеста: монета и числа того раздела, откуда она. */
export interface DigestCoin {
  sym: string;
  icon?: string[];
  /** Поток или перевес денег, $ — у NetFlow и лонг/шорта. */
  net?: number;
  /** Кошельков в потоке. */
  w?: number;
  addr?: string;
  /** Размер сделки или позиции, $. */
  v?: number;
  buy?: boolean;
  long?: boolean;
  /** Кошелёк сделки. */
  wa?: string;
  cls?: CoinClass;
  /** Доля денег в лонге, %. */
  pct?: number;
}

export interface DigestLs {
  long: DigestCoin[];
  short: DigestCoin[];
}

export interface DigestFund {
  sym: string;
  ex: string;
  /** Ставка в сутки, %. */
  day: number;
  /** Другие биржи, где у монеты перекос в ту же сторону (с октября 2026). */
  also?: string[];
}

export interface DigestUnlock {
  sym: string;
  name: string;
  ts: number;
  tokens: number;
  usd: number | null;
  pct: number | null;
  kind: "cliff" | "monthly";
}

/** Строка крупного движения биткоина в выпуске. */
export interface DigestBtcRow {
  a: string;
  ex: string;
  btc: number;
  v: number;
  n?: number;
}

/** Сигнал табло: из какой вкладки, куда указывает и число, на котором стоит. */
/** Событие календаря в выпуске — те же поля, что у CalEv, без лишних. */
export interface DigestCalEv {
  k: CalEv["k"];
  t: number;
  sym?: string;
  cc?: string;
  m?: string;
  title?: string;
  n?: number;
  usd?: number;
  pct?: number;
  when?: string;
  mp?: number;
  day?: boolean;
}

export interface DigestSignal {
  k: "fng" | "etf" | "btcx" | "whales" | "liq" | "oi" | "fund" | "pcr";
  d: -1 | 0 | 1;
  v: number;
}

export interface DigestItem {
  /** 2 — выпуск со сводкой, рынком, институционалами, биткоином и лидерами. */
  v?: number;
  sig?: DigestSignal[];
  mkt?: {
    fng?: { v: number; d1: number; d7: number };
    btc?: { px: number; ch: number };
    eth?: { px: number; ch: number };
    cap?: { v: number; ch: number };
    dom?: { btc: number; d1: number; eth: number };
    alt?: { v: number; d1: number };
  };
  inst?: {
    etf: { c: string; day: number; v: number; n: number }[];
    top?: { t: string; v: number }[];
    bot?: { t: string; v: number }[];
  };
  btc?: {
    in?: number;
    out?: number;
    net?: number;
    full?: boolean;
    ex?: { ex: string; net: number }[];
    buy?: DigestBtcRow[];
    sell?: DigestBtcRow[];
  };
  lead?: {
    spot?: { a: string; pnl: number; win: number; tr: number };
    /** Первое место рейтинга Hyperliquid (с октября 2026). */
    perp?: { a: string; pnl: number; win: number; tr: number };
    btc?: { a: string; pnl: number; btc: number; roi: number };
  };
  /** by — чьи данные о блоках (подпись источника в строке). */
  halv?: { left: number; eta: number; next: number; by?: string };
  /** v3: ликвидации за сутки со всех бирж. */
  liq?: { L: number; S: number; n: number; ex: number; coins: { sym: string; L: number; S: number }[];
    big?: { sym: string; ex: string; usd: number; L: boolean } };
  /** v3: открытый интерес и фандинг (средний за 8 ч, %) по BTC и ETH. */
  oi?: Partial<Record<"btc" | "eth", { oi: number; ch: number | null; pch: number | null; ex: number;
    fund: number | null; fex: number }>>;
  /** v3: опционы — весь интерес $, Put/Call, DVOL, крупнейшая экспирация недели. */
  opt?: Partial<Record<"btc" | "eth", { px: number; n: number; pcr: number | null; dvol?: number;
    next?: { ts: number; n: number; mp: number; pcr: number | null } }>>;
  /** v3: важное на неделю вперёд из календаря. */
  cal?: DigestCalEv[];
  id: number;
  /** Дата выпуска по UTC, YYYY-MM-DD. */
  day: string;
  at: number;
  /** Окно выпуска: сутки до `to`, в секундах. */
  from: number;
  to: number;
  flow?: { net?: number; buy?: number; sell?: number; up?: number; dn?: number; in: DigestCoin[]; out: DigestCoin[] };
  spot?: DigestCoin[];
  rot?: { usd?: number; pairs?: number; w?: number; src: RotSide[]; dst: RotSide[] };
  /** Выпуски до разделения — один список; новые — крипта и акции с металлами. */
  ls?: DigestLs | { crypto: DigestLs; rwa: DigestLs };
  perp?: DigestCoin[] | { crypto: DigestCoin[]; rwa: DigestCoin[] };
  fund?: { hi: DigestFund[]; lo: DigestFund[] };
  unl?: DigestUnlock[];
  likes: number;
  comments: number;
  /** Сколько человек раскрывали выпуск — каждый считается один раз. */
  views?: number;
  liked: boolean;
}

export interface DigestReply {
  ok: boolean;
  items: DigestItem[];
  /** Автору закрыты комментарии. */
  muted?: boolean;
  /** Человек просил присылать в Telegram новый выпуск. */
  notify?: boolean;
  /** Владелец бота: удаляет любые комментарии. */
  mod?: boolean;
  error?: string;
}

export interface DigestComment {
  id: number;
  /** Пусто у анонимного: имя не уходит с сервера. */
  name: string;
  anon?: boolean;
  text: string;
  at: number;
  mine: boolean;
}

export interface DigestCommentsReply {
  ok: boolean;
  items: DigestComment[];
  more: boolean;
}

/** Ответ на лайк, комментарий или удаление: отказ приходит с причиной. */
export interface DigestActReply {
  ok: boolean;
  error?: "empty" | "too_long" | "links" | "too_fast" | "day_limit" | "muted" | "not_found" | "forbidden" | "no_user" | "db";
  liked?: boolean;
  likes?: number;
  views?: number;
  item?: DigestComment;
  wait?: number;
  max?: number;
}

/** Перевод комментария: same — он уже на языке читателя. */
export interface DigestTranslation {
  ok: boolean;
  text?: string;
  src?: string;
  same?: boolean;
  error?: string;
}

/* --- Карта ликвидаций ---------------------------------------------------- */

/** Уровень карты: цена середины корзины и оценка ликвидаций по плечам, $. */
export interface LiqBucket {
  p: number;
  /** Лонги — по плечам в порядке LiqMapReply.levs. */
  L: number[];
  S: number[];
}

export interface LiqMapReply {
  ok: boolean;
  error?: string;
  sym: string;
  range: string;
  /** Цена сейчас — закрытие последней свечи. */
  px: number;
  step: number;
  lo: number;
  /** Биржи, что ответили: модель складывает их. */
  ex: string[];
  levs: number[];
  buckets: LiqBucket[];
  /** Накоплено от цены до ±2 / ±5 / ±10 %. */
  cum: Record<string, { L: number; S: number }>;
  /** Путь цены за окно (≤60 точек), последняя — цена сейчас. */
  path?: number[];
  /** Открытый интерес всех ответивших бирж, $. */
  oi?: number;
  /** Сколько из него модель видит, $: позиции, открытые за окно и ещё живые. */
  seen?: number;
  /** Свечи окна для графика цены на карте: [откр, макс, мин, закр]. */
  ohlc?: [number, number, number, number][];
  /** Настоящие ликвидации бирж по тем же свечам: [лонги $, шорты $]. */
  real?: [number, number][];
  /** С какого времени есть лента ликвидаций (unix, с): у окон длиннее — только хвост. */
  realFrom?: number;
  /** Первая сборка монеты — без предыстории (догружается); сервер скоро пересоберёт. */
  partial?: boolean;
  at: number;
}

/** Дата экспирации опционов: интерес в монетах, страйки — [страйк, колы, путы]. */
export interface OptExpiry {
  /** YYYY-MM-DD. */
  d: string;
  /** Момент экспирации, сек (08:00 UTC). */
  ts: number;
  c: number;
  p: number;
  /** Объём за сутки в монетах. */
  vc: number;
  vp: number;
  /** Max Pain — цена, при которой покупатели опционов получат меньше всего. */
  mp: number;
  /** Волатильность на деньгах, % годовых (Deribit; 0 — нет данных). */
  iv: number;
  /** Перекос: IV пута минус IV колла около 25 дельты, пункты. */
  sk: number;
  k: [number, number, number][];
}

export interface OptTrade {
  t: number;
  e: string;
  k: number;
  cp: "C" | "P";
  /** Сторона агрессора: b — купил, s — продал. */
  s: "b" | "s";
  a: number;
  /** Номинал, $. */
  n: number;
  /** Уплаченная премия, $. */
  pr: number;
  iv: number;
  /** Номер блочной сделки, общий у её ног; пусто — обычная сделка. */
  blk: string;
}

export type OptCoin = [string, number, number, number?, number?];

export interface OptionsReply {
  ok: boolean;
  error?: string;
  sym: string;
  at: number;
  px: number;
  exp: OptExpiry[];
  /** Открытый интерес по биржам: [имя, $]. */
  ex: [string, number][];
  /** Индекс волатильности Deribit: значение, изменение за сутки, почасовой путь. */
  dvol: { v: number; chg: number; path: number[] } | null;
  big: OptTrade[];
  /** Номинал за сутки по агрессору: колы/путы × купили/продали; h — часов ленты. */
  flow: { cb: number; cs: number; pb: number; ps: number; h: number } | Record<string, never>;
  /** Порог крупной сделки, $ номинала. */
  bigMin?: number;
  /** Есть ли у монеты лента сделок Deribit (поток и крупные сделки). */
  tape?: boolean;
  /** Все монеты экрана: [тикер, интерес $, бирж, Put/Call, IV месячной даты %]. */
  coins?: OptCoin[];
}


/** Высота последнего блока биткоина, блок следующего халвинга и среднее время блока, с. */
/** Монета, по которой строится карта ликвидаций. */
export interface LiqCoin {
  s: string;
  /** Оборот фьючерсов за сутки, $. */
  v: number;
  ex: string[];
}

export interface LiqCoinsReply {
  ok: boolean;
  coins: LiqCoin[];
  at: number;
}

/* ── Bitcoin: биржевые потоки, крупные выводы, рейтинг ─────────────────── */

/** Поток BTC через биржи за окно. «Покупка» — вывод с биржи, «продажа» — завод. */
export interface BtcFlowWin {
  /** Заведено на биржи, BTC. */
  in: number;
  /** Выведено с бирж, BTC. */
  out: number;
  /** Чистый вывод: out − in. Плюс — монеты уходят с бирж. */
  net: number;
  nin: number;
  nout: number;
  ex: { ex: string; in: number; out: number }[];
  /** Накопленный чистый вывод по окну, 25 точек от нуля. */
  tr: number[];
  /** Сканер работает дольше окна — сумма полная. */
  full: boolean;
}

/** Поток бирж BSC за окно: доллары, заведённые на биржи и выведенные с них. */
export interface BscExFlowWin {
  in: number;
  out: number;
  /** Вывод минус завод: плюс — деньги уходят с бирж. */
  net: number;
  nin: number;
  nout: number;
  /** Монет, которые выводят с бирж (итог > 0) и заводят (итог < 0). */
  up?: number;
  dn?: number;
  ex: { ex: string; in: number; out: number }[];
  coins: {
    sym: string; token: string; in: number; out: number; net: number;
    qin: number; qout: number; n: number; sp: number[];
    /** Логотипы по убыванию доверия — как у строк NetFlow DEX. */
    icon?: string[];
  }[];
  tr: number[];
  full: boolean;
}

export interface BscExFlowReply {
  ok: boolean;
  error?: string;
  since: number;
  /** Адресов бирж: проверенных и выученных адресов пополнения. */
  labels: number;
  learned: number;
  wins: Record<string, BscExFlowWin | undefined>;
}

export interface BtcFlowReply {
  ok: boolean;
  error?: string;
  price: number;
  /** С какого момента есть данные. */
  since: number;
  height: number;
  at: number;
  labels: number;
  wins: Record<string, BtcFlowWin | undefined>;
}

/** Что сканер знает о кошельке помимо движений. */
interface BtcExtra {
  /** Остаток на адресе по последней проверке, BTC. */
  bal?: number;
  txs?: number;
  /** В базе сервисного аккаунта. */
  base?: boolean;
  /** Кошелёк биржевого фонда — тикер (своя разметка сканера). */
  etf?: string;
}

export interface BtcMove extends BtcExtra {
  /** Сколько транзакций кошелька с этой биржей склеено в строку. */
  n?: number;
  tx: string;
  t: number;
  a: string;
  ex: string;
  btc: number;
  v: number;
  px: number;
}

export interface BtcBigReply {
  ok: boolean;
  error?: string;
  win: string;
  side: "buy" | "sell";
  min: number;
  tot: Record<"buy" | "sell", { n: number; btc: number; v: number }>;
  full: boolean;
  since: number;
  rows: BtcMove[];
  /** Биржа, по которой отфильтрованы строки и итог; "" — все. */
  ex?: string;
  /** Время последнего записанного блока, unix с: по нему сервер видит, что сканер стоит. */
  at?: number;
  /** Через какие биржи прошли движения выбранной стороны — кнопки фильтра. */
  byEx?: { ex: string; n: number; w: number; btc: number; v: number }[];
}

export interface BtcTrader extends BtcExtra {
  a: string;
  pnl: number;
  roi: number;
  /** Доля выводов, купленных дешевле нынешней цены, %. */
  win: number;
  tr: number;
  buys: number;
  sells: number;
  /** Накоплено: выведено минус заведено, BTC. */
  btc: number;
  bought: number;
  sold: number;
  /** Средняя цена покупки. */
  avg: number;
  inv: number;
  /** Биржа, с которой больше всего движений. */
  ex: string;
  days: number;
  first: number;
  last: number;
  /** Зафиксировано продажами и на руках по нынешней цене, $. */
  real?: number;
  unreal?: number;
}

export type BtcRankKind = "pnl" | "roi" | "act";

export interface BtcRankReply {
  ok: boolean;
  error?: string;
  days: number;
  price: number;
  n: number;
  full: boolean;
  since: number;
  pnl: BtcTrader[];
  roi: BtcTrader[];
  act: BtcTrader[];
}

export interface BtcWalletReply extends BtcExtra {
  ok: boolean;
  error?: string;
  addr: string;
  price: number;
  /** Адрес сам принадлежит бирже. */
  ex: string;
  book: Omit<BtcTrader, "a"> | null;
  /** Кривая результата после каждого движения `[секунды, $]`, последняя — сейчас. */
  curve?: [number, number][];
  /** Биржи кошелька: [биржа, выведено BTC, заведено BTC]. */
  exs?: [string, number, number][];
  moves: { tx: string; buy: boolean; btc: number; v: number; px: number; t: number; ex: string }[];
}

/** Ликвидация: биржа, монета, время (сек), лонг ли закрыт, цена, $. */
export interface LiqEv {
  ex: string;
  s: string;
  t: number;
  L: boolean;
  px: number;
  usd: number;
}

export interface LiqsReply {
  ok: boolean;
  error?: string;
  win: string;
  sym: string;
  at: number;
  tot: { L: number; S: number; n: number };
  /** [биржа, лонги $, шорты $]. */
  ex: [string, number, number][];
  coins: [string, number, number][];
  /** [начало корзины, лонги $, шорты $]. */
  bars: [number, number, number][];
  step: number;
  feed: LiqEv[];
  big: LiqEv | null;
  /** Биржа → когда она последний раз отвечала (событие или удачный опрос), сек. */
  live: Record<string, number>;
  /** Все источники ленты, в порядке показа. */
  srcs?: string[];
  /** С какого момента идёт запись, сек. */
  since: number | null;
}

export interface OiChg {
  "1h": number | null;
  "4h": number | null;
  "24h": number | null;
  all: number | null;
}

export interface OiHistReply {
  ok: boolean;
  error?: string;
  sym: string;
  range: string;
  at: number;
  t: number[];
  px: number[];
  oi: number[];
  /** Слои графика: [биржа ("" — остальные), ряд $]. */
  stack: [string, number[]][];
  chg: OiChg;
  pchg: OiChg;
  /** [биржа, интерес $, изменение за окно %]. */
  ex: [string, number, number | null][];
  fund: {
    /** [биржа, ставка за 8 ч %, годовых %, выплата раз в N ч]. */
    ex: [string, number, number, number][];
    /** [начало 8 ч, средняя ставка за 8 ч %]. */
    bars: [number, number][];
    avg?: number;
    apr?: number;
    days?: number;
  };
}

/** Событие календаря — договор с wt_calendar.py (проверка — validEv в
 *  src/lib/calendar.ts). «earn» и when — только в выпусках дайджеста до
 *  29.12.2026: отчётов компаний в календаре больше нет. */
export interface CalEv {
  k: "macro" | "fomc" | "opt" | "unl" | "earn" | "list" | "cme";
  t: number;
  imp: "high" | "mid" | "low";
  /** Валюта страны данных: USD, EUR, JPY (GBP — в старых выпусках дайджеста). */
  cc?: string;
  /** Макро: код события (cpi, nfp, rate…) и кто его публикует (BLS, ECB…). */
  m?: string;
  src?: string;
  /** Событие дня: час не назначен (решение Банка Японии). */
  day?: boolean;
  /** Английское название ведомства (для источника в раскрытии). */
  title?: string;
  /** Поля событий только из выпусков дайджеста до 29.12.2026 (отчёты,
   *  экспирации опционов, разлоки). */
  when?: "pre" | "post" | "day";
  sym?: string;
  n?: number;
  mp?: number;
  usd?: number;
  pct?: number | null;
}

export interface CalReply {
  ok: boolean;
  at: number;
  items: CalEv[];
}

/** Трейдер для копирования: его закрытые сделки за 30 дней (сколько, в плюс) и итог, $. */
export interface AtLeader {
  wallet: string;
  trades: number;
  wins: number;
  pnl: number;
  /** Самая долгая его позиция за полгода, ч (отбор — не дольше 14 дней). */
  hold_h: number;
  /** Отбор 11.12.2026: позиций за полгода, умение (дефлированный Шарп, %), средний ход цены в его пользу
   *  за позицию (%), ROI (%), худшая позиция (% капитала), на кого из стоящих выше похож. */
  entries?: number; dsr?: number; edge?: number; roi?: number; worst?: number; twin?: string;
  /** Перепроверка по его полным сделкам с Hyperliquid (12.12.2026): ok — прошёл бы все правила (цифры строки —
   *  по его полным сделкам), wait — проверяется (цифры — из базы бота). */
  hl?: "ok" | "wait";
  /** Найден среди пограничных: по базе бота не прошёл это правило (данных мало), по полным сделкам — все. */
  near?: string;
}

/** Ответ закрытой вкладки владельца (/api/owner/autotrade). */
export interface AutotradeReply {
  ok: boolean;
  /** Модуль включён кнопкой «Старт» (по умолчанию — выключен). */
  on: boolean;
  live: AtLive | null;
  /** Счета друзей (правило владельца 01.12.2026): ключи — только у службы, сюда не приходят. */
  accounts?: AtAccount[];
  /** Сохранённые трейдеры — только добавленные владельцем (06.12.2026), торгуем только с ними. */
  kept?: AtKept[];
  /** Забаненные владельцем кандидаты (06.12.2026): не опрашиваем, в отобранных их нет; новые — первыми. */
  banned?: { wallet: string; at: number }[];
  /** Портфель элитного трейдера Bitget (14–15.12.2026; параллельно со своим OKX, подписчики повторяют сделки бота):
   *  свой «Старт», состояние — как у OKX. Не подключали — нет. */
  bitget?: { on: boolean; live: AtLive | null };
}

/** Сохранённый трейдер и наша статистика с ним по всем счетам. */
export interface AtKept {
  wallet: string;
  trades: number;
  wins: number;
  /** Итог наших сделок с ним, $. */
  pnl: number;
  /** На скольких счетах (свой и друзей) были сделки с ним. */
  accounts: number;
  /** Первая наша сделка с ним (добавлен владельцем без сделок — когда добавлен), мс. */
  since: number;
  /** Его последняя сделка на Hyperliquid, мс (опрос службы и профиль); нет — не знаем. */
  last?: number;
  /** Его первая фьючерсная сделка на Hyperliquid, мс (профиль службы, раз в сутки) — сколько дней счёту; нет — не знаем. */
  first?: number;
  /** Его фьючерсы на Hyperliquid за весь период и место в рейтинге сохранённых (правила владельца
   *  06.12.2026): закрытий, винрейт %, с какой сделки история (мс), ROI % за всё время (от среднего
   *  капитала; null — не посчитать), профит-фактор (null — минусов нет, ∞), место (по среднему месту
   *  из трёх). Нет — служба ещё собирает историю. */
  perp?: { closes: number; wr: number; from: number; roi: number | null; pf: number | null; place: number;
    /** В чистом убытке (ROI ниже 0 или профит-фактор ниже 1) — после прибыльных (07.12.2026). */
    loss?: boolean };
  /** Карточка отбора по его сделкам с Hyperliquid за 180 дней (служба, раз в сутки; правило владельца
   *  11.12.2026: «всю инфу хочу видеть») — как у кандидата, плюс какие правила он не прошёл бы.
   *  Нет — служба ещё не посчитала. */
  card?: AtTraderCard;
}

/** Счёт друга: торговля по тем же правилам от его капитала; свой «Старт»/«Стоп». */
export interface AtAccount {
  id: string;
  name: string;
  on: boolean;
  /** Служба ведёт этот счёт (ключ принят, на связи). */
  alive: boolean;
  equity: number | null;
  /** Позиций бота на его счёте. */
  opens: number;
  trades: number;
  /** Итог закрытых сделок, $. */
  net: number;
  /** Ключ не принят, нет хранилища и т.п.; нет — пусто. */
  error: string;
  simulated: boolean;
}

/** Позиция бота на OKX — копия позиции трейдера. */
export interface AtLiveOpen {
  coin: string;
  inst: string;
  side: number;
  opened: number;
  px: number;
  notional: number;
  mark?: number;
  upl?: number;
  /** Цена ликвидации по оценке OKX; нет — OKX её не дал (риска ликвидации нет или кросс без оценки). */
  liq?: number;
  /** Маржа сделки, % капитала (его доля капитала в позиции — от нашей доступной маржи). */
  margin_pct?: number;
  /** Плечо позиции (его, не выше 10×). */
  lev?: number;
  /** Стойло (0, 1, 2) и его капитал на входе — треть капитала, $. */
  slot?: number;
  slot_cap?: number;
  /** Режим маржи — как у трейдера: «isolated» — его доля капитала и плечо; «cross» — его капитал — половина стойла. */
  td?: string;
  /** Трейдер, которого копируем; нет — позиция подхвачена без записи (закрыть самому). */
  wallet?: string;
  /** Трейдер вышел — бот закрывает позицию (причина). */
  exit_why?: string;
  /** Копия в плюсе — закрываем сначала лимитом мейкера (до 20 с), остаток — по рынку. */
  exit_maker?: boolean;
}

/** Закрытая сделка бота на OKX. */
export interface AtLiveTrade {
  coin: string;
  inst: string;
  side: number;
  opened: number;
  closed: number;
  px_in: number;
  px_out: number;
  pnl: number;
  why: string;
  /** Трейдер, за которым была сделка. */
  wallet?: string;
}

/** Статистика закрытых сделок счёта (свой или друга). */
export interface AtLiveStats {
  trades: number; win_pct: number; net: number; avg_win: number; avg_loss: number;
  pf: number | null; max_dd: number; per_day: number; fees: number; funding: number;
}

/** Разворот друга во вкладке: статистика, история сделок, позиции бота и журнал по его счёту. */
export interface AtAccountDetail {
  ok: true;
  id: string;
  stats: AtLiveStats;
  equity_curve: [number, number][];
  /** Последние сделки (до 200) по времени закрытия; статистика — по всем. */
  trades: AtLiveTrade[];
  opens: AtLiveOpen[];
  events: string[];
}

/** Счёт фьючерсов трейдера на площадке Hyperliquid (профиль раз в сутки). */
export interface AtPerp {
  acct?: number;
  ntl?: number;
  margin?: number;
  withdrawable?: number;
  /** [бумага, размер со знаком, вход, стоимость $, итог $, доходность маржи %, ликвидация, кросс ли, плечо, маржа $, фандинг с открытия $] */
  pos: [string, number, number, number, number, number, number, boolean, number, number, number][];
}

/** Профиль трейдера с Hyperliquid — служба снимает раз в сутки (всё, что отдаёт Hyperliquid о кошельке). */
export interface AtProfile {
  at: number;
  /** Первая фьючерсная сделка, мс (история perpAllTime и последние сделки); нет — не знаем. */
  first?: number;
  perp: { main?: AtPerp; xyz?: AtPerp };
  /** Спот: [монета, всего, в ордерах, вложено $]. */
  spot: [string, number, number, number][];
  /** История счёта по периодам (day, week, month, allTime, perp…): капитал, итог, оборот. */
  portfolio: Record<string, { acct?: number; pnl?: number; vlm?: number }>;
  /** Последние сделки (до 2000): сколько, закрытий, в плюс, винрейт, итог, комиссии, оборот, ликвидаций; частые бумаги [бумага, сделок, итог]. */
  fills: { n?: number; from?: number; to?: number; closes?: number; wins?: number; win_pct?: number; pnl?: number; plus?: number; minus?: number;
    fees?: number; volume?: number; liq?: number; coins: [string, number, number][] };
  /** Открытые ордера и стопы: [бумага, buy/sell, размер, цена, цена срабатывания, вид, только на закрытие]. */
  orders: [string, string, number, number, number, string, boolean][];
  /** Стейкинг HYPE: delegated, undelegated, totalPendingWithdrawal. */
  stake: Record<string, number>;
}

/** Трейдер из отбора на сутки (его сделки за 30 дней в базе бота). */
export interface AtTraderCard {
  trades?: number; wins?: number; pnl?: number; hold_h?: number; first?: number; days?: number; entries?: number;
  liq?: number; plus?: number; minus?: number; deps?: number; acct?: number; roi?: number;
  /** Отбор 11.12.2026: последняя сделка окна, доля коротких (до 20 мин) %, ход в его пользу %, худшая
   *  позиция % капитала, позиций с доливом в минус, оборот капиталов в сутки, Шарп (дневной), умение %. */
  last?: number; short?: number; edge?: number; worst?: number; down?: number; turn?: number; sr?: number; dsr?: number;
  /** Сверка с Hyperliquid (13.12.2026): пополнений счёта за окно — по истории счёта. */
  deposits?: number;
  /** Только у карточки сохранённого (по его сделкам с Hyperliquid): какие правила отбора он не прошёл бы
   *  (пусто — прошёл бы), каких по карточке не проверить (окно неполное, капитала нет, умение не посчитано),
   *  на какие сутки (мс), с какой даты сделки сплошь до сегодня (мс), окно не всё (Hyperliquid хранит
   *  последние 10 000 сделок). */
  fails?: string[]; unsure?: string[]; day?: number; from?: number; capped?: boolean;
}

/** Разворот трейдера во вкладке: отбор, снимок счёта из опроса, профиль Hyperliquid, наши сделки с ним. */
export interface AtTraderDetail {
  ok: true;
  wallet: string;
  card: AtTraderCard | null;
  /** Снимок из опроса: когда, капитал, позиции [бумага, размер, вход, плечо, маржа, кросс ли, итог, ликвидация, стоимость]. */
  now: { at: number; acct: number; pos: [string, number, number, number, number, boolean, number, number, number][] } | null;
  profile: AtProfile | null;
  kept: AtKept | null;
  ours: { trades: number; wins: number; net: number };
  trades: AtLiveTrade[];
}

/** Реальная торговля (служба whale-autotrade). */
export interface AtLive {
  alive: boolean;
  heartbeat: number;
  simulated: boolean;
  error: string;
  equity: number | null;
  /** Позиции бота: три стойла по трети капитала, в каждом одна. */
  opens: AtLiveOpen[];
  /** Трейдеры на сутки: кандидаты (по их сделкам за полгода, отбор 11.12.2026); нет — ещё не отобраны. */
  leaders?: {
    /** top — кандидаты (до 100) и сверх них сохранённые из сегодняшнего отбора (вкладка показывает их своим списком). */
    day: number; count: number; wallets: number; top: AtLeader[];
    /** Отбор по шагам: [правило, сколько кошельков прошло его и все прежние] и
     *  [правило «залётных», сколько было бы отобрано без него одного]. */
    funnel?: { steps: [string, number][]; without: [string, number][] };
    /** Сохранённых трейдеров (торгуем только с ними). */
    kept?: number;
    /** Отобранных фильтром сегодня, но забаненных владельцем (в top их нет). */
    banned?: number;
    /** Перепроверка по полным сделкам Hyperliquid (12.12.2026; в базе бота сделок бывает меньше): подтверждены,
     *  проверяются, отсеяны — кошелёк и правила, которые он не прошёл бы (в top их нет). */
    hl_ok?: number; hl_wait?: number; hl_out?: { wallet: string; fails: string[] }[];
    /** Пограничные по базе (не прошли одно правило о количестве данных): найдено по полным сделкам, всего, ещё проверяем. */
    hl_near?: number; near_total?: number; near_wait?: number;
    /** Пограничные, не прошедшие сверку (13.12.2026): кошелёк, правило, которое не прошёл по базе, причины сверки. */
    near_out?: { wallet: string; rule: string; fails: string[] }[];
  } | null;
  /** Позиции счёта (ручные владельца — все, кроме позиций бота). */
  positions: { instId: string; upl?: string }[];
  last_skip?: { coin: string; side: number; why: string; at: number } | null;
  /** Бумаги, которыми OKX не даёт торговать этому счёту (исключены на неделю). */
  blocked?: string[];
  /** Запрет ключу OKX (например, 50124 — рынок фьючерсов закрыт ключу): ордера не проходят. */
  key_problem?: string;
  /** Ордер входа (рыночный) отправлен в at по цене OKX около px — исполнение проверяется. */
  pending?: { inst: string; side: number; px: number; at: number } | null;
  /** Опрос сохранённых на Hyperliquid по кругу (5 кошельков в минуту): последний — кто, когда, удачно ли; сколько в круге. */
  /** Опрос сохранённых: последний в круге (wallet; пусто — все с копиями), сколько в круге (wallets) и
   *  с открытыми копиями — мимо круга, каждые 30 с (hot). */
  /** ws — WebSocket Hyperliquid (15.12.2026): на связи ли, на скольких трейдеров подписан, последняя его сделка (мс, 0 — не было). */
  scan?: { at: number; wallet: string; wallets: number; hot: number; ok: boolean; ws?: { on: boolean; users: number; event: number } } | null;
  /** Пропуски сигналов за сутки по причинам: код → сколько (см. SKIP_LABELS). */
  skips_24h?: Record<string, number>;
  events: string[];
  stats: AtLiveStats;
  equity_curve: [number, number][];
  trades: AtLiveTrade[];
}

/** Макро-глобус (wt_macro.py): показатель страны — последнее значение и
 *  значение периодом раньше, их периоды («2026-11», «2026-Q3») и тренд:
 *  1 — хорошо, -1 — плохо, 0 — без изменений. */
export interface MacroInd {
  v: number;
  p: number;
  at: string;
  pat: string;
  /** Направление: +1 — улучшается, -1 — ухудшается, 0 — обычные колебания. */
  d: -1 | 0 | 1;
  /** Оценка движения модели, от -1 до +1. */
  m: number;
  /** Оценка уровня (от -1 до +1) и норма страны — только вместе; нет нормы — нет обоих. */
  l?: number;
  n?: number;
  /** Источник ряда. */
  s: "oecd" | "estat" | "wb" | "ilo";
}

/** Страна: цвет по индексу (g — хорошо, y — средне, r — плохо, n — данных мало),
 *  индекс 0–100 и его половины «сейчас» (xl) и «движение» (xm), показатели. */
export interface MacroCountry {
  c: "g" | "y" | "r" | "n";
  x?: number;
  xl?: number;
  xm?: number;
  /** Фаза делового цикла по опережающему индикатору ОЭСР: подъём, замедление,
   *  спад, восстановление. Нет индикатора или он не сдвинулся — нет и фазы. */
  ph?: "up" | "slow" | "down" | "rec";
  i: Partial<Record<"cpi" | "une" | "gdp" | "ip" | "cli", MacroInd>>;
}

export interface MacroReply {
  ok: boolean;
  at: number;
  countries: Record<string, MacroCountry>;
}
