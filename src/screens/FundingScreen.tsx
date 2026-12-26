/**
 * Перекосы фандинга — отдельным экраном в боковом меню, сразу под картой
 * ликвидаций: где лонги или шорты сейчас переплачивают сильнее всего.
 *
 * Раньше он был плиткой «Аналитики», но по смыслу ближе к карте: и то и
 * другое — про фьючерсы и плечо, про то, кто и сколько платит за позицию.
 * Доступ — с Премиумом, как и всё приложение.
 *
 * Модуль целиком (сервер wt_fund.py, расчёт lib/fund.ts, тесты, права) —
 * в README, раздел «Фандинг». Тело экрана — в предохранителе: упадёт оно,
 * исчезнет только список, а не всё приложение.
 */
import { useEffect, useMemo, useState } from "react";
import { useApp } from "../store/app";
import { useLive } from "../store/live";
import { t } from "../i18n/t";
import type { LangCode } from "../i18n/types";
import { haptic } from "../lib/telegram";
import { useNow } from "../lib/tick";
import { num, pct, usd } from "../lib/format";
import { fundingSideKey, showSym } from "../lib/labels";
import { Boundary } from "../components/Boundary";
import { CoinIcon } from "../components/CoinIcon";
import { Card, Chips, Empty, Row, SectionTitle, Skeleton, VenueReel } from "../components/ui";
import { fetchFund, fetchFundFind } from "../lib/api";
import { syncNow } from "../lib/sync";
import {
  FUND_PAGE, FUND_VENUES, RATE_TINY, boardTotal, cleanQuery, dayAmount, everyHours, leftParts, pageCount, payAmount,
  rateDigits, validFind, validPage, validRows, venueName, type FundFind, type FundRow,
} from "../lib/fund";
import { Frame } from "./Screen";

export function FundingScreen() {
  const lang = useApp((s) => s.lang);
  return (
    <Frame title={t(lang, "ui_tab_funding")}>
      <Card>
        {/* Подсказка — под заголовком, а не сбоку: рядом с ней длинное
            «Экстремальные ставки» рвалось посреди слова. */}
        <SectionTitle help={["q_fund_1", "q_fund_2"]}>{t(lang, "fund_title")}</SectionTitle>
        <p className="note">{t(lang, "fund_hint")}</p>
        <Boundary name="fund" fallback={<Empty text={t(lang, "fund_fail")} />}>
          <FundBody />
        </Boundary>
      </Card>
    </Frame>
  );
}

/**
 * Как часто биржа платит. Отдельной подписью для часа: «каждые 1 ч» — это не
 * по-русски, а раз в час платит Hyperliquid, то есть половина списка.
 */
function everyLabel(lang: LangCode, per: number): string {
  const hours = everyHours(per);
  return hours <= 1
    ? t(lang, "fund_hourly")
    : t(lang, "fund_every", { h: String(hours) });
}

/**
 * Ставка в %: две значащие цифры (rateDigits) — ненулевая ставка не
 * выглядит нулём; меньше RATE_TINY — «<0,000001%». sign — со знаком
 * (суточная справа), без — по модулю (сторону подписывают слова).
 */
function rateText(v: number, sign: boolean): string {
  if (Math.abs(v) < RATE_TINY) return `${sign ? (v > 0 ? "+" : "−") : ""}<${pct(RATE_TINY, 6, false)}`;
  return sign ? pct(v, rateDigits(v)) : pct(Math.abs(v), rateDigits(v), false);
}

/** Ставка за выплату — по модулю: сторону («лонги платят») пишут слова рядом. */
const payRate = (v: number) => rateText(v, false);

/**
 * Сколько осталось до выплаты. До часа — минуты с секундами, дальше часы с
 * минутами: секунды на третьем часу никому не нужны, а в последние минуты
 * именно они и нужны.
 */
function leftTime(lang: LangCode, next: number, now: number, per: number): string | null {
  const left = leftParts(next, now, per);
  if (!left) return null;
  if (left.h === 0 && left.m === 0 && left.s === 0) return t(lang, "flow_now");
  const { h, m, s: ss } = left;
  const body = h > 0
    ? `${h}${t(lang, "unit_hour")} ${String(m).padStart(2, "0")}${t(lang, "unit_min")}`
    : `${m}:${String(ss).padStart(2, "0")}`;
  return t(lang, "fund_in", { t: body });
}

/**
 * Часы до следующей выплаты. Своим маленьким компонентом, а не строкой в
 * подписи: раз в секунду перерисовывается только он, а не сорок строк со
 * значками монет.
 */
function FundCountdown({ at, per }: { at: number; per: number }) {
  const lang = useApp((s) => s.lang);
  const now = useNow();
  const text = leftTime(lang, at, now, per);
  return text ? <i className="nb fund-left">{text}</i> : null;
}

/**
 * Частота коротко: «/4 ч». Деньги за выплату длиннее ставки, и со словами
 * («$18,72 каждые 4 ч») хвост уезжал под правый столбец. Рядом с суммой за
 * сутки строкой ниже косая черта читается однозначно.
 */
const everyShort = (lang: LangCode, per: number) =>
  `/${everyHours(per)}${t(lang, "unit_hour")}`;

/** Быстрые суммы: столько, сколько обычно и заводят. */
const CALC_STEPS = [100, 1000, 10_000, 100_000];
/** Быстрые плечи: единица — это «без плеча», дальше привычные ступени. */
const CALC_LEVS = [1, 3, 5, 10, 25];

/**
 * Сколько своих денег и с каким плечом — для всего списка сразу.
 *
 * Фандинг платят с объёма позиции, а не со своих денег: вошёл сотней на
 * пятом плече — платишь и получаешь как за пятьсот. Поэтому полей два, а
 * под ними стоит объём, от которого и считаются деньги в строках.
 *
 * Поля одни на все монеты, а не свои у каждой: сумма у человека одна, а
 * сравнить он хочет, что она принесёт на разных монетах. Своя кнопка у
 * каждой строки заставляла бы вводить её заново и, главное, отнимала у
 * строки ширину — на узком экране от подписи оставались обрывки.
 *
 * Пустое поле — это пустые строки: пока человек не назвал сумму, в списке
 * стоят проценты. Подставлять свою значило бы показать ему чужой счёт.
 */
function FundCalcBar() {
  const lang = useApp((s) => s.lang);
  const amount = useApp((s) => s.fundAmount);
  const setAmount = useApp((s) => s.setFundAmount);
  const lev = useApp((s) => s.fundLev);
  const setLev = useApp((s) => s.setFundLev);
  const [text, setText] = useState(amount ? String(amount) : "");
  const [levText, setLevText] = useState(lev > 1 ? String(lev) : "");

  /* Пробелы и запятые — то, как числа пишут руками; цифры из них достаём
     сами, иначе поле выглядит сломанным. */
  const parse = (v: string) => Number(v.replace(/\s/g, "").replace(",", ".")) || 0;

  return (
    <div className="calc">
      <div className="calc-row">
        <label className="calc-in">
          <span>{t(lang, "calc_amount")}</span>
          <input
            value={text}
            onChange={(e) => {
              const raw = e.target.value.replace(/[^\d.,\s]/g, "");
              setText(raw);
              setAmount(parse(raw));
            }}
            inputMode="decimal"
            placeholder="100"
            aria-label={t(lang, "calc_amount")}
          />
        </label>
        <label className="calc-in calc-lev">
          <span>{t(lang, "calc_lev")}</span>
          <input
            value={levText}
            onChange={(e) => {
              const raw = e.target.value.replace(/[^\d]/g, "").slice(0, 3);
              setLevText(raw);
              setLev(Number(raw) || 1);
            }}
            inputMode="numeric"
            placeholder="1"
            aria-label={t(lang, "calc_lev")}
          />
        </label>
      </div>
      <Chips<number>
        value={amount}
        options={CALC_STEPS.map((v) => ({ id: v, label: usd(v) }))}
        onChange={(v) => {
          setAmount(v);
          setText(String(v));
        }}
      />
      <Chips<number>
        value={lev}
        options={CALC_LEVS.map((v) => ({ id: v, label: `${v}×` }))}
        onChange={(v) => {
          setLev(v);
          setLevText(v > 1 ? String(v) : "");
        }}
      />
      {/* Объём позиции — то число, с которого биржа берёт фандинг. Без него
          «сто долларов на пятом плече» и деньги в строках не сходятся. */}
      {amount > 0 ? (
        <p className="calc-size">
          {t(lang, "calc_size")} <b>{usd(amount * lev)}</b>
        </p>
      ) : null}
      {/* Оговорка одна на список: цена за это время тоже ходит, и её движение
          может перекрыть любую ставку. Обещать заработок нельзя. */}
      <p className="calc-note">{t(lang, "calc_note")}</p>
    </div>
  );
}

/**
 * Ставок ещё нет: сервер только что перезапущен или первая выгрузка ушла
 * раньше, чем он опросил биржи. Раньше здесь стояло «сейчас нет сильных
 * аномалий» — неправда, данных просто не было, — а следующий опрос сервера
 * был через три минуты. Теперь экран сам переспрашивает с растущей паузой,
 * а через минуту без ответа честно говорит, что не получилось.
 */
const WAIT_STEPS = [3_000, 5_000, 8_000, 12_000, 15_000, 20_000];

function FundWaiting() {
  const lang = useApp((s) => s.lang);
  const [step, setStep] = useState(0);
  const failed = step >= WAIT_STEPS.length;

  useEffect(() => {
    if (failed) return;
    const id = setTimeout(() => {
      void syncNow().finally(() => setStep((n) => n + 1));
    }, WAIT_STEPS[step]);
    return () => clearTimeout(id);
  }, [step, failed]);

  if (failed) {
    return (
      <Empty
        text={t(lang, "fund_fail")}
        hint={
          <button type="button" className="lq-retry" onClick={() => setStep(0)}>{t(lang, "ui_retry")}</button>
        }
      />
    );
  }
  return (
    <>
      <p className="fund-wait">{t(lang, "fund_wait")}</p>
      <Skeleton rows={5} />
    </>
  );
}

/**
 * Фандинг: где сейчас перекос и на какую сторону.
 *
 * Раздел был про одну биржу — Hyperliquid, — и её значок стоял уголком
 * плитки. Бирж теперь три, все децентрализованные (правило владельца
 * 19.12.2026), поэтому уголка нет, а выбор площадки стоит
 * внутри раздела первой строкой. Биржи выбирают по одной: общая доска со
 * всех сразу оказалась перечнем повторов — одна монета стояла в ней по разу
 * на биржу, и биржа была единственным, чем строки различались.
 *
 * Перекосы показываются все, а не верхние сорок: список листается
 * страницами, первая приходит с общей выгрузкой, остальные — запросом.
 *
 * Сравнивать ставки между биржами можно только приведя их к одному сроку:
 * Hyperliquid, dYdX и Lighter платят каждый час, а другие площадки — раз в
 * четыре или восемь, и одна и та же цифра означает у них разное. Срок этот — сутки: в годовых те же
 * ставки дают «-1971%», а это не перекос, а бессмыслица — ставка держится
 * часы, а не год. Поэтому главное число строки — процент в сутки, а ставка
 * за выплату и её частота стоят подписью: по ним видно, откуда он взялся.
 */
function FundBody() {
  const lang = useApp((s) => s.lang);
  const fund = useLive((s) => s.fund);
  const counts = useLive((s) => s.fundN);
  /* Деньги в строках считаются с объёма позиции: биржа берёт фандинг с него,
     а не с того, что человек внёс своего. */
  const amount = useApp((s) => s.fundAmount) * useApp((s) => s.fundLev);

  /* Строки от сервера проверяются (lib/fund.ts): сломанная строка не роняет
     экран, чужая биржа не появляется. Один раз на выгрузку, а не на каждую
     перерисовку (набор в поиске, смена страницы). */
  const boards = useMemo(() => new Map(FUND_VENUES.map((v) => [v.id, validRows(fund[v.id])])), [fund]);
  const have = FUND_VENUES.filter((v) => (boards.get(v.id) ?? []).length > 0);
  /* Биржа не выбрана или её доска опустела — берём первую, что есть: пустой
     раздел с выбранной биржей выглядит поломкой, хотя выбор просто устарел. */
  const [want, setEx] = useState("");
  const ex = have.some((v) => v.id === want) ? want : (have[0]?.id ?? "");
  const [page, setPage] = useState(1);
  const [more, setMore] = useState<FundRow[] | null>(null);
  const [busy, setBusy] = useState(false);
  /* Страница не пришла — это сбой сети, а не «нет аномалий». */
  const [pageErr, setPageErr] = useState(false);
  const [again, setAgain] = useState(0);

  // Сменилась биржа — это другая доска, и она с начала.
  useEffect(() => {
    setPage(1);
    setMore(null);
  }, [ex]);

  useEffect(() => {
    if (!ex || page === 1) {
      setMore(null);
      setBusy(false);
      setPageErr(false);
      return;
    }
    /* Пока страница шла, выбрали другую биржу или страницу — ответ уже
       не к месту, его не ставим. */
    let gone = false;
    setBusy(true);
    setPageErr(false);
    void fetchFund(ex, (page - 1) * FUND_PAGE, FUND_PAGE).then((r) => {
      if (gone) return;
      const got = validPage(r);
      setBusy(false);
      /* Доска стала короче, пока человек листал: страницы больше нет. Это не
         «аномалий нет» (раньше так и писали) — возвращаем к первой. */
      if (got && !got.rows.length) {
        setMore(null);
        setPage(1);
        return;
      }
      setMore(got ? got.rows : []);
      setPageErr(!got);
    });
    return () => {
      gone = true;
    };
  }, [ex, page, again]);

  const first = boards.get(ex) ?? [];
  const total = boardTotal(counts, ex, first.length);
  const pages = pageCount(total);
  const at = Math.min(page, pages);
  const rows = at === 1 ? first : more ?? [];

  const go = (to: number) => {
    if (to < 1 || to > pages || to === at || busy) return;
    haptic("select");
    setPage(to);
  };

  /* Поиск монеты (просьба владельца 20.12.2026): запрос — как тикер; пока
     он не пуст, вместо доски биржи — эта монета на всех биржах. */
  const [q, setQ] = useState("");
  const query = cleanQuery(q);

  if (!have.length) return <FundWaiting />;

  return (
    <>
      <FundFindBar value={q} onChange={setQ} />
      {query ? null : <VenueReel<string>
        value={ex}
        onChange={setEx}
        label={t(lang, "fund_title")}
        options={have.map((v) => ({
          id: v.id,
          /* Логотип биржи идёт через тот же кружок, что и монеты: если
             картинка не дойдёт, на её месте останется буква, а не пустота. */
          ic: <CoinIcon sym={v.name} icon={[v.logo]} size={28} />,
          label: v.name,
        }))}
      />}
      <FundCalcBar />
      {query ? <FundFound q={query} amount={amount} /> : <>
      {busy && !rows.length ? <Skeleton rows={4} /> : null}
      {/* Страница не пришла — это сбой сети, а не «нет аномалий». */}
      {!busy && !rows.length && pageErr ? (
        <Empty text={t(lang, "fund_fail")} hint={
          <button type="button" className="lq-retry" onClick={() => setAgain((n) => n + 1)}>{t(lang, "ui_retry")}</button>
        } />
      ) : null}
      {rows.length ? <FundLines rows={rows} amount={amount} /> : null}

      {pages > 1 ? (
        /* Свои подписи для читалки экрана: «← Назад» у кнопки страницы
           совпадало с кнопкой выхода с экрана (ревизия 25.12.2026). */
        <nav className="pager fund-pager" aria-label={t(lang, "fund_title")}>
          <button type="button" disabled={at <= 1 || busy} onClick={() => go(at - 1)}
                  aria-label={t(lang, "fund_page_prev")}>←</button>
          <span>{num(at)} / {num(pages)}</span>
          <button type="button" disabled={at >= pages || busy} onClick={() => go(at + 1)}
                  aria-label={t(lang, "fund_page_next")}>→</button>
        </nav>
      ) : null}
      </>}
      {/* Источник — под досками всегда: открытые данные децентрализованных
          бирж (права — wt_fund.py). */}
      <p className="note fund-src">{t(lang, "fund_src")}</p>
    </>
  );
}

/**
 * Строки доски — и для листания, и для поиска монеты: одинаково в обоих.
 * Подписи здесь переносятся, а не обрезаются многоточием, как в остальных
 * списках: в них стоит объяснение числа — сколько платят и как часто, — и
 * обрубок «0,0749% каж…» не объясняет ничего.
 */
function FundLines({ rows, amount }: { rows: FundRow[]; amount: number }) {
  const lang = useApp((s) => s.lang);
  const open = useApp((s) => s.open);
  return (
    <div className="fund-rows">{rows.map((f) => (
      <Row
        key={`${f.ex}-${f.sym}`}
        icon={<CoinIcon sym={f.sym} size={30} />}
        title={showSym(f.sym)}
        /* Биржа — меткой у названия: на общей доске одна монета стоит
           несколькими строками, и различает их только она. */
        badge={venueName(f.ex)}
        /* Кто кому платит и откуда взялся суточный процент: ставка за
           выплату и то, как часто её платят. */
        /* Введена сумма — на месте ставки за выплату стоят деньги за ту
           же выплату: это она и есть, только в долларах, и держать рядом
           оба числа значит занимать строку дважды одним и тем же. */
        sub={
          /* Разделители — промежутки, а не точки в тексте: подпись здесь
             переносится, и точка оставалась висеть в конце обрывка.
             Число с частотой — одним куском: перенос между «4» и «ч»
             рвал именно то, ради чего эта подпись и стоит. */
          <span className="fund-sub">
            <i>{t(lang, fundingSideKey(f.rate))}</i>
            <i className={amount > 0 ? "nb calc-pay" : "nb"}>
              {amount > 0
                ? `${usd(payAmount(amount, f))}${everyShort(lang, f.per)}`
                : `${payRate(f.rate)} ${everyLabel(lang, f.per)}`}
            </i>
          </span>
        }
        /* Ликвидность второй строкой, а не в одну с первой: вместе они
           обрывались на многоточии ровно там, где стояла сумма. Биржа
           отдаёт что-то одно — открытый интерес или оборот. */
        sub2={
          <span className="fund-sub">
            {/* Суточные деньги — тоже слева, а не под процентом справа:
                правый столбец от них разъезжался, и подписи слева
                оставалось меньше ста пикселей. */}
            {amount > 0 ? (
              <i className="nb calc-pay">
                {usd(dayAmount(amount, f))} {t(lang, "fund_daily")}
              </i>
            ) : null}
            {/* Монеты с малым оборотом на доске тоже (правило владельца
                20.12.2026) — по этой строке и видно, насколько рынок
                живой. Биржа не дала ни того, ни другого — не пишем
                ничего, а не «$0»: ноль здесь значил бы «не знаем». */}
            {f.oi > 0 || f.vol > 0 ? (
              <i className="nb">
                {f.oi > 0
                  ? `${t(lang, "fund_oi")} ${usd(f.oi)}`
                  : `${t(lang, "fund_vol")} ${usd(f.vol)}`}
              </i>
            ) : null}
            {/* Когда спишут следующую: до неё ставка ещё может уйти в
                другую сторону, и через минуту заплатят не то, что тут
                написано. Без этого числа строка про «в сутки» обещает
                больше, чем знает. */}
            {f.next ? <FundCountdown at={f.next} per={f.per} /> : null}
          </span>
        }
        value={rateText(f.day, true)}
        tone={f.day >= 0 ? "up" : "dn"}
        valueSub={t(lang, "fund_daily")}
        onClick={() => open("coin", f.sym)}
      />
    ))}</div>);
}

/**
 * Строка поиска монеты. Набирают как угодно — «btc», «Eth-usd»: в запрос
 * уходит тикер (cleanQuery). Крестик — очистить и вернуться к доске.
 */
function FundFindBar({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const lang = useApp((s) => s.lang);
  return (
    <div className="fund-find">
      <input
        type="search"
        value={value}
        onChange={(e) => onChange(e.target.value.slice(0, 24))}
        placeholder={t(lang, "fund_find")}
        aria-label={t(lang, "fund_find")}
        enterKeyHint="search"
        autoCapitalize="characters"
        autoCorrect="off"
        autoComplete="off"
        spellCheck={false}
      />
      {value ? (
        <button type="button" className="fund-find-x" aria-label={t(lang, "fund_find_clear")}
                onClick={() => { haptic("select"); onChange(""); }}>×</button>
      ) : null}
    </div>
  );
}

/** Пока набирают, сервер не спрашиваем на каждую букву. */
const FIND_WAIT = 300;

/**
 * Монета на всех биржах — её нынешний фандинг. Ищет сервер по готовым доскам
 * (/api/fund?q=): первой — точное совпадение, потом тикеры, что с него
 * начинаются. Нет такой — так и пишем; сбой сети — «не удалось» и «ещё раз»,
 * а не «нет монеты».
 */
function FundFound({ q, amount }: { q: string; amount: number }) {
  const lang = useApp((s) => s.lang);
  /* undefined — ждём ответа, null — сбой. */
  const [got, setGot] = useState<FundFind | null | undefined>(undefined);
  const [again, setAgain] = useState(0);

  useEffect(() => {
    let gone = false;
    setGot(undefined);
    const id = setTimeout(() => {
      void fetchFundFind(q).then((r) => {
        if (!gone) setGot(validFind(r));
      });
    }, FIND_WAIT);
    return () => {
      gone = true;
      clearTimeout(id);
    };
  }, [q, again]);

  if (got === undefined) return <Skeleton rows={3} />;
  if (got === null) {
    return (
      <Empty text={t(lang, "fund_fail")} hint={
        <button type="button" className="lq-retry" onClick={() => setAgain((n) => n + 1)}>{t(lang, "ui_retry")}</button>
      } />
    );
  }
  if (!got.rows.length) return <Empty text={t(lang, "fund_find_none", { q: got.q })} />;
  return <FundLines rows={got.rows} amount={amount} />;
}
