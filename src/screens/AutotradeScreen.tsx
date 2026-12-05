/**
 * «Автоторговля» — закрытая вкладка владельца: копирование трейдеров
 * Hyperliquid на фьючерсах OKX (крипта, акции, металлы).
 *
 * Видит её только владелец: пункт меню показывается по `me.owner`, а данные
 * сервер отдаёт лишь по подписи Telegram владельца — остальным 404, как у
 * несуществующего адреса (wt_autotrade.py, whale_api.py). Тексты — по-русски
 * и в словарь не вынесены: это служебный экран одного человека.
 *
 * Сверху — реальная торговля (служба whale-autotrade), ниже — бэктест-повтор
 * последних 30 дней по тем же правилам (ночью и по кнопке).
 */
import { useEffect, useState } from "react";
import { Frame } from "./Screen";
import { Action, Card, Empty, Row, SectionTitle, Skeleton } from "../components/ui";
import { TrendChart } from "../components/Chart";
import { autotradeAccount, autotradeKeptRemove, autotradeRun, autotradeStart, autotradeStop, fetchAutotrade,
  fetchAutotradeAccount } from "../lib/api";
import { shortInst, skipsLine } from "../lib/autotrade";
import { pct, usd } from "../lib/format";
import { toast } from "../components/Toast";
import type { AtAccount, AtAccountDetail, AtGroup, AtKept, AtLeader, AtLive, AtLiveOpen, AtLiveStats, AtLiveTrade, AtStats,
  AtSummary, AutotradeReply } from "../lib/types";

/** Как часто вкладка берёт свежее состояние с сервера, пока открыта. */
const REFRESH_MS = 30_000;

/** Кошелёк коротко: «0x1234567890…». */
const wal = (w: string): string => (w.length > 12 ? `${w.slice(0, 10)}…` : w || "—");

/** Трейдеры для копирования: кошелёк, их сделки за 30 дней и итог. */
function Leaders({ title, rows }: { title: string; rows: AtLeader[] }) {
  return (
    <>
      <SectionTitle>{title}</SectionTitle>
      <Card pad={false}>
        {rows.length ? rows.slice(0, 15).map((w) => (
          <Row key={w.wallet} title={wal(w.wallet)} sub={`${w.trades} сделок за 30 дней · в плюс ${w.wins} (${pct(100 * w.wins / Math.max(1, w.trades), 0, false)})`
            + ` · самая долгая позиция ${w.hold_h} ч`}
               value={usd(w.pnl, true)} tone={w.pnl >= 0 ? "up" : "dn"} />
        )) : <Row title="Трейдеров нет" wrap sub="ни у кого за 30 дней нет 5–200 сделок с винрейтом от 98 %, ROI от 10 % и позициями, закрытыми полностью в течение 7 дней (и без «залётных»: стаж от 14 дней, 2 разных дня, без ликвидаций, плюсы не меньше 2 × минусов, счёт в убытке пополняли не больше 2 раз, в убыточную позицию доливали не больше 3 раз), — бот не входит" />}
      </Card>
    </>
  );
}

const when = (ms: number) =>
  ms > 0 ? new Date(ms).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";

const pf = (v: number | null) => (v === null ? "∞" : v.toFixed(2));

function StatsRows({ s }: { s: AtStats }) {
  return (
    <>
      <Row title="Итог" value={usd(s.net, true)} tone={s.net >= 0 ? "up" : "dn"}
           valueSub={`${s.trades} сделок`} />
      <Row title="Прибыльных" value={pct(s.win_pct, 1, false)}
           valueSub={`ср. ${usd(s.avg_win, true)} / ${usd(s.avg_loss, true)}`} />
      <Row title="Profit factor" value={pf(s.pf)} />
      <Row title="Макс. просадка" value={usd(-s.max_dd)} tone="dn"
           valueSub={`худшая серия: ${s.worst_streak} (${usd(s.worst_streak_usd, true)})`} />
      <Row title="Открытые на конец" wrap
           sub={`дольше всех — ${Math.round(s.longest_h)} ч; провал внутри сделки — до ${usd(-s.max_mae)}`}
           value={s.open ? `открыто ${s.open}` : "все закрыты"} {...(s.open ? { tone: "dn" as const } : {})}
           valueSub={s.open ? usd(s.unrealized, true) : ""} />
    </>
  );
}

function Groups({ title, rows, label }: { title: string; rows: AtGroup[]; label?: (k: string) => string }) {
  if (!rows.length) return null;
  return (
    <>
      <SectionTitle>{title}</SectionTitle>
      <Card pad={false}>
        {rows.map((g) => (
          <Row key={g.key} title={label ? label(g.key) : g.key} sub={`${g.trades} сделок · ${pct(g.win_pct, 0, false)} в плюс`}
               value={usd(g.net, true)} tone={g.net >= 0 ? "up" : "dn"} valueSub={`PF ${pf(g.pf)}`} />
        ))}
      </Card>
    </>
  );
}

const price = (v: number) => (v >= 1000 ? v.toLocaleString("ru-RU", { maximumFractionDigits: 2 })
  : v.toPrecision(5).replace(/\.?0+$/, ""));

/** Общая статистика повтора — на что смотреть в первую очередь. */
function Overview({ s }: { s: AtSummary }) {
  const f = s.full;
  const dep = s.sizing.deposit || 1;
  const share = (v: number) => `${v >= 0 ? "+" : ""}${((v / dep) * 100).toFixed(1)}% капитала`;
  return (
    <>
      <SectionTitle>Бэктест: общая статистика</SectionTitle>
      <Card pad={false}>
        <Row title="Итог" value={usd(f.net, true)} tone={f.net >= 0 ? "up" : "dn"} valueSub={share(f.net)}
             sub={`${when(s.period.from)} — ${when(s.period.to)} · капитал ${usd(s.sizing.deposit)} → ${usd(s.sizing.deposit_end)}`} />
        <Row title="Винрейт" value={pct(f.win_pct, 1, false)} sub={`${f.trades} сделок · ${s.per_day} в день`}
             tone={f.win_pct >= 50 ? "up" : "dn"} />
        <Row title="Средняя сделка" value={usd(f.trades ? f.net / f.trades : 0, true)}
             sub={`прибыль ${usd(f.avg_win, true)} · убыток ${usd(f.avg_loss, true)}`} />
        <Row title="Profit factor" value={pf(f.pf)} tone={f.pf === null || f.pf >= 1.3 ? "up" : "dn"}
             sub="сумма прибылей / сумма убытков" />
        <Row title="До комиссий" value={usd(f.net + f.fees, true)} tone={f.net + f.fees >= 0 ? "up" : "dn"}
             sub={`комиссии ${usd(f.fees)}: плюс до них — у копирования есть преимущество, его съедают затраты`} wrap />
        {s.halves.length === 2 ? (
          <Row title="Половины периода" value={`${usd(s.halves[0] ?? 0, true)} / ${usd(s.halves[1] ?? 0, true)}`}
               tone={(s.halves[0] ?? 0) > 0 && (s.halves[1] ?? 0) > 0 ? "up" : "dn"}
               sub={(s.halves[0] ?? 0) > 0 && (s.halves[1] ?? 0) > 0 ? "плюс в обеих — похоже, не случайность"
                 : "плюс не в обеих — правила пока не доказаны"} wrap />
        ) : null}
        <Row title="Макс. просадка" value={usd(-f.max_dd)} tone="dn" valueSub={share(-f.max_dd)}
             sub="с провалами внутри сделок" />
        <Row title="Худшая серия" value={`${f.worst_streak} подряд`} {...(f.worst_streak ? { tone: "dn" as const } : {})}
             valueSub={usd(f.worst_streak_usd, true)} />
        <Row title="Самая долгая сделка" value={`${Math.round(f.longest_h)} ч`}
             sub={`провал внутри сделки — до ${usd(-f.max_mae)}`} />
      </Card>
    </>
  );
}

/** «1 сделка», «3 сделки», «5 сделок». */
const deals = (n: number) => {
  const d = n % 10, h = n % 100;
  return `${n} ${d === 1 && h !== 11 ? "сделка" : d >= 2 && d <= 4 && (h < 12 || h > 14) ? "сделки" : "сделок"}`;
};

const EXIT_ORDER = ["трейдер вышел", "трейдер ликвидирован", "ликвидация", "открыта"];
const EXIT_LABEL: Record<string, string> = {
  "трейдер вышел": "Вслед за трейдером", "трейдер ликвидирован": "Трейдер ликвидирован",
  "ликвидация": "Наша ликвидация", "открыта": "Открыта на конец данных",
};

/** Откуда плюс и минус: итог по причине выхода и винрейт, нужный для нуля. */
function Exits({ s }: { s: AtSummary }) {
  const f = s.full;
  if (!f.trades) return null;
  const rank = (k: string) => (EXIT_ORDER.includes(k) ? EXIT_ORDER.indexOf(k) : EXIT_ORDER.length);
  const rows = [...s.by_exit].sort((a, b) => rank(a.key) - rank(b.key));
  const lost = rows.reduce((acc, g) => acc + Math.min(0, g.net), 0);
  // Винрейт безубытка: W × средняя прибыль = (1 − W) × средний убыток.
  const need = f.avg_win > 0 && f.avg_loss < 0 ? (-f.avg_loss / (f.avg_win - f.avg_loss)) * 100 : null;
  return (
    <>
      <SectionTitle>Бэктест: откуда плюс и минус</SectionTitle>
      <Card pad={false}>
        {rows.map((g) => (
          <Row key={g.key} title={EXIT_LABEL[g.key] ?? g.key}
               sub={`${deals(g.trades)} (${pct((g.trades / f.trades) * 100, 0, false)}) · в среднем ${usd(g.net / g.trades, true)}`}
               value={usd(g.net, true)} tone={g.net >= 0 ? "up" : "dn"}
               valueSub={g.net < 0 && lost < 0 ? `${pct((g.net / lost) * 100, 0, false)} всех минусов` : ""} />
        ))}
        {need !== null ? (
          <Row title="Винрейт для нуля" value={pct(need, 1, false)} tone={f.win_pct >= need ? "up" : "dn"}
               sub={`сейчас ${pct(f.win_pct, 1, false)}: прибыль ${usd(f.avg_win, true)} против убытка ${usd(f.avg_loss, true)}`} />
        ) : null}
      </Card>
    </>
  );
}

/** Открытая позиция модели: не дошла до выхода к концу данных. Это бэктест —
 *  реальных денег здесь нет; настоящая позиция — в «Реальной торговле на OKX». */
function Active({ s }: { s: AtSummary }) {
  return (
    <>
      <SectionTitle>Бэктест: открытая позиция модели</SectionTitle>
      <Card pad={false}>
        {s.active.length ? s.active.map((a, i) => (
          <Row key={i} wrap
               title={`${a.coin} · ${a.side > 0 ? "лонг" : "шорт"}`}
               sub={`вход ${when(a.entry)} по ${price(a.px_in)} · сейчас ${price(a.px_out)} · выход — вместе с трейдером`
                 + ` · держим ${Math.round(a.held_h)} ч · провал до ${usd(-a.mae)}`}
               value={usd(a.usd, true)} tone={a.usd >= 0 ? "up" : "dn"} valueSub={pct(a.pct, 2)} />
        )) : <Row title="Открытых позиций нет" sub="Ждём новой позиции отобранного трейдера" wrap />}
      </Card>
    </>
  );
}


/** Реальная торговля на OKX: счёт, позиция бота, статистика, сделки. */
/** Статистика закрытых сделок счёта (свой и друга): итог, винрейт, PF, просадка. */
function LiveStatsRows({ s }: { s: AtLiveStats }) {
  return (
    <>
      <Row title="Итог" value={usd(s.net, true)} tone={s.net >= 0 ? "up" : "dn"}
           sub={`${s.trades} сделок · ${s.per_day} в день`} valueSub={`комиссии ${usd(s.fees, true)} · фандинг ${usd(s.funding, true)}`} />
      <Row title="Винрейт" value={pct(s.win_pct, 1, false)} tone={s.win_pct >= 50 ? "up" : "dn"}
           sub={`прибыль ${usd(s.avg_win, true)} · убыток ${usd(s.avg_loss, true)}`} />
      <Row title="Profit factor" value={pf(s.pf)} />
      <Row title="Макс. просадка" value={usd(-s.max_dd)} tone="dn" sub="по закрытым сделкам" />
    </>
  );
}

/** Закрытые сделки — новые сверху: бумага, сторона, вход → выход, причина, трейдер. */
function TradeRows({ trades, limit }: { trades: AtLiveTrade[]; limit: number }) {
  return (
    <>
      {[...trades].reverse().slice(0, limit).map((t, i) => (
        <Row key={i} wrap title={`${shortInst(t.inst)} · ${t.side > 0 ? "лонг" : "шорт"}`}
             sub={`${when(t.opened)} по ${price(t.px_in)} → ${when(t.closed)}${t.px_out ? ` по ${price(t.px_out)}` : ""} · ${t.why}`
               + (t.wallet ? ` · трейдер ${wal(t.wallet)}` : "")}
             value={usd(t.pnl, true)} tone={t.pnl >= 0 ? "up" : "dn"} />
      ))}
    </>
  );
}

/** Позиция бота коротко (разворот друга). */
function OpenRow({ op }: { op: AtLiveOpen }) {
  return (
    <Row wrap title={`${op.slot !== undefined ? `Стойло ${op.slot + 1} · ` : ""}${shortInst(op.inst)} · ${op.side > 0 ? "лонг" : "шорт"}`}
         sub={`вход ${when(op.opened)} по ${price(op.px)} · ${usd(op.notional)}${op.lev ? ` · плечо ${op.lev}×` : ""}`
           + `${op.td === "isolated" ? " · изолированная" : op.td === "cross" ? " · кросс" : ""}`
           + ` · трейдер ${wal(op.wallet ?? "")}${op.exit_why ? ` · закрываем: ${op.exit_why}` : ""}`}
         value={op.upl !== undefined ? usd(op.upl, true) : "—"} tone={(op.upl ?? 0) >= 0 ? "up" : "dn"} />
  );
}

const DETAIL_PAGE = 30;   // сделок друга в развороте — по 30 (сервер отдаёт до 200 последних)

/** Разворот друга: его статистика, график итога, позиции бота, история сделок и журнал.
 *  Грузится при открытии и заново, когда у счёта изменились сделки или позиции (stamp). */
function FriendDetail({ id, stamp }: { id: string; stamp: string }) {
  const [d, setD] = useState<AtAccountDetail | "load" | "err" | "gone">("load");
  const [shown, setShown] = useState(DETAIL_PAGE);
  useEffect(() => {
    let alive = true;
    void fetchAutotradeAccount(id).then((r) => {
      if (alive) setD(r === null ? "err" : r.ok ? r : "gone");
    });
    return () => { alive = false; };
  }, [id, stamp]);
  if (d === "load") return <Row title="Статистика загружается…" />;
  if (d === "err") return <Row title="Статистика не загрузилась" tone="dn" sub="нет связи с сервером — откройте ещё раз" />;
  if (d === "gone") return <Row title="Такого счёта уже нет" tone="dn" sub="обновите вкладку" />;
  return (
    <div className="at-detail">
      <LiveStatsRows s={d.stats} />
      {d.equity_curve.length > 1 ? <TrendChart values={d.equity_curve.map((p) => p[1])} /> : null}
      <Row title={`Позиции бота: ${d.opens.length}`} sub={d.opens.length ? "сейчас на его счёте" : "сейчас позиций нет"} />
      {d.opens.map((op) => <OpenRow key={op.inst} op={op} />)}
      <Row title={`История сделок: ${d.stats.trades}`} wrap
           sub={d.trades.length ? (d.stats.trades > d.trades.length ? `показаны последние ${d.trades.length}` : "новые сверху")
             : "закрытых сделок пока нет"} />
      <TradeRows trades={d.trades} limit={shown} />
      {d.trades.length > shown ? (
        <Action kind="ghost" onClick={() => setShown((n) => n + DETAIL_PAGE)}>{`Показать ещё (${d.trades.length - shown})`}</Action>
      ) : null}
      {d.events.length ? (
        <>
          <Row title="Журнал бота по его счёту" />
          {[...d.events].reverse().slice(0, 10).map((e, i) => <Row key={i} title={e} wrap />)}
        </>
      ) : null}
    </div>
  );
}

function Live({ l, on }: { l: AtLive; on: boolean }) {
  const s = l.stats;
  const opens = l.opens;
  const mine = new Set(opens.map((o) => o.inst));
  const manual = l.positions.filter((p) => !mine.has(p.instId));
  return (
    <>
      <SectionTitle>{l.simulated ? "Торговля на OKX — демо-счёт" : "Реальная торговля на OKX"}</SectionTitle>
      <Card pad={false}>
        <Row title="Бот" wrap
             value={!l.alive ? "не отвечает" : on ? "торгует" : "остановлен"}
             tone={l.alive && on ? "up" : "dn"}
             sub={l.alive ? `на связи ${when(l.heartbeat)}${on ? "" : " · «Старт» — чтобы входил в сделки"}`
               : `последний сигнал жизни ${when(l.heartbeat)} — служба whale-autotrade не работает`} />
        {l.leaders ? (
          <Row title="Трейдеров для копирования" value={String(l.leaders.count)} tone={l.leaders.count > 0 ? "up" : "dn"} wrap
               sub={`винрейт от 98 %, ROI за 30 дней от 10 %, 5–200 сделок за 30 дней, торгуют от 14 дней в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов, счёт в убытке пополняли не больше 2 раз, в убыточную позицию доливали не больше 3 раз, каждая позиция закрыта полностью в течение 7 дней — из ${l.leaders.wallets} трейдеров с закрытиями; список — раз в сутки`
                 + (l.leaders.kept ? `; плюс сохранённых (мимо фильтров) — ${l.leaders.kept}` : "")} />
        ) : null}
        {l.scan ? (
          <Row title="Опрос отобранных" value={`${Math.ceil(l.scan.wallets / 2)} мин круг`} wrap {...(l.scan.ok ? {} : { tone: "dn" as const })}
               sub={`прямо с Hyperliquid по кругу, два трейдера в минуту (основная площадка и xyz) — единственный источник входов: последний — ${wal(l.scan.wallet)} ${when(l.scan.at)}`
                 + (l.scan.ok ? "" : " — Hyperliquid не ответил, дальше по кругу")} />
        ) : null}
        {l.error ? <Row title="Ошибка" sub={l.error} tone="dn" wrap /> : null}
        {l.key_problem ? (
          <Row title="OKX не принимает ордера бота" tone="dn" wrap
               sub={`${l.key_problem}. Сигналы есть — дело в правах ключа; бумаги не исключаются, бот проверяет снова раз в 30 минут.`} />
        ) : null}
        <Row title="Капитал счёта" value={l.equity != null ? usd(l.equity) : "—"}
             sub={"копирование трейдеров: винрейт от 98 %, ROI за 30 дней от 10 % (5–200 сделок за 30 дней; не «залётные» — торгуют от 14 дней в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов, счёт в убытке пополняли не больше 2 раз, в убыточную позицию доливали не больше 3 раз), каждую позицию закрывают полностью в течение 7 дней; список — раз в сутки; сохранённые (больше 3 сделок в плюс с нами) — всегда, мимо фильтров; "
               + "сигналы — только с Hyperliquid: отобранные опрашиваются по кругу, два в минуту (база бота — только для отбора трейдеров и бэктеста); три стойла по трети капитала, одно — на трейдера, по одной позиции на бумагу: трейдер открыл позицию — бот занимает свободное стойло (его следующие позиции — в том же стойле, вместе не больше стойла) и входит в ту же сторону рыночным ордером, когда цена не хуже 0,8 % от его цены входа (цена хуже — ждём до 10 минут за всеми трейдерами сразу); неликвидную крипту не берём — оборот монеты на OKX за сутки от 10 млн $ (акции и золото xyz — без этого правила); для сигнала стойло — как весь депозит: маржа — как у него: изолированная — та же доля стойла, какую он вложил в позицию от своего капитала, но не больше половины стойла, плечо — его, но не выше 5× (он доложил маржу в позицию — докладываем и мы, до половины стойла); кросс — и у нас кросс, а весь его капитал — половина стойла (вторая — запас против ликвидации; позиция — половина стойла × его позиция / его капитал, не больше 5 стойл; ликвидацию держит весь счёт); последняя его сделка в стойле закрылась — стойло свободно; держим, сколько держит он (выхода по времени нет); "
               + "дальше — как он: долил — доливаем в его пропорции, пока маржа позиции меньше половины её стойла (дальше не усредняем), закрыл часть — закрываем ту же долю; доливы и частичные закрытия — лимитным ордером по своей стороне стакана (комиссия мейкера меньше), не исполнился за 20 секунд — переставляем по новой цене, пока не исполнится; закрыл 90 % позиции и больше — закрываем всё; зеркало по времени: его позиция — раз в 30 секунд с Hyperliquid, его тейки и стопы повторяем сразу, как сработали; своего тейка и стопа нет; стоп-кран: убыток всех кросс-копий трейдера больше половины стойла + 10 % (столько дала бы его полная ликвидация) — зеркало сломано, закрываем их по рынку"} />
      </Card>

      <SectionTitle>{`Позиции бота: ${opens.length}`}</SectionTitle>
      <Card pad={false}>
        {opens.map((op) => [
          <Row key={op.inst} wrap title={`${op.slot !== undefined ? `Стойло ${op.slot + 1} · ` : ""}${shortInst(op.inst)} · ${op.side > 0 ? "лонг" : "шорт"}`}
               sub={`вход ${when(op.opened)} по ${price(op.px)} · сейчас ${op.mark ? price(op.mark) : "—"}`
                 + ` · трейдер ${wal(op.wallet ?? "")} · ${usd(op.notional)}${op.lev ? ` · плечо ${op.lev}×` : ""}`
                 + `${op.margin_pct ? ` · маржа ${op.margin_pct}% капитала${op.td === "isolated" ? " (изолированная)" : op.td === "cross" ? " (кросс: его капитал — половина стойла)" : ""}` : ""}`
                 + `${op.slot_cap ? ` · стойло ${usd(op.slot_cap)}` : ""}`}
               value={op.upl !== undefined ? usd(op.upl, true) : "—"} tone={(op.upl ?? 0) >= 0 ? "up" : "dn"} />,
          <Row key={`${op.inst}:exit`} title={op.exit_why ? "Закрываем по рынку" : "Выход"} wrap
               {...(op.exit_why || !op.wallet ? { tone: "dn" as const } : {})}
               sub={op.exit_why ? `${op.exit_why} — бот закрывает позицию рыночным ордером`
                 : !op.wallet ? "трейдер неизвестен (запись позиции потеряна) — вслед за ним её не ведём; бот её не закрывает — закройте её сами в OKX"
                 : `вместе с трейдером ${wal(op.wallet)}: его позицию проверяем раз в 30 секунд — сработал его тейк или стоп, закрыл часть, долил — `
                   + "мы так же: лимитом по стакану; закрыл — закрываем по рынку"} />,
        ])}
        {l.pending ? (
          <Row wrap title={`${shortInst(l.pending.inst)} · ${l.pending.side > 0 ? "лонг" : "шорт"} · вход`}
               sub={`рыночный ордер отправлен ${when(l.pending.at)} при цене ${price(l.pending.px)} — проверяем исполнение; биржа снимет без сделки — входа не будет`} />
        ) : null}
        {opens.length || l.pending ? null : <Row title="Позиций бота нет" sub="Ждём: отобранный трейдер откроет позицию — бот входит с ним в свободное стойло (треть капитала): маржа — как у него (изолированная — его доля капитала от стойла, до половины, плечо — его до 5×; кросс — его капитал — половина стойла)" wrap />}
        {manual.map((p) => (
          <Row key={p.instId} wrap title={`${shortInst(p.instId)} · не бота`}
               sub="Открыта вами — бот на эту бумагу не входит"
               value={p.upl ? usd(Number(p.upl), true) : ""} />
        ))}
        {l.blocked?.length ? (
          <Row title="OKX не даёт торговать" wrap
               sub={`${l.blocked.map(shortInst).join(", ")} — исключены на 7 дней; бот копирует сделки на других бумагах`} />
        ) : null}
        {l.skips_24h && Object.keys(l.skips_24h).length ? (
          <Row title="Пропуски сигналов за сутки" wrap sub={skipsLine(l.skips_24h)} />
        ) : null}
        {l.last_skip ? (
          <Row title="Последний пропуск" wrap
               sub={`${l.last_skip.coin} ${l.last_skip.side > 0 ? "лонг" : "шорт"} · ${when(l.last_skip.at)} — ${l.last_skip.why}`} />
        ) : null}
      </Card>

      {l.leaders ? <Leaders title={`Трейдеры на сутки: ${l.leaders.count} из ${l.leaders.wallets}`} rows={l.leaders.top} /> : null}
      {l.leaders?.funnel?.steps.length ? (
        <>
          <SectionTitle>Отбор трейдеров по шагам</SectionTitle>
          <Card pad={false}>
            {l.leaders.funnel.steps.map(([name, n], i) => (
              <Row key={name} title={name} value={String(n)}
                   sub={i === 0 ? "за 30 дней до начала суток" : "осталось после этого правила и всех выше"} />
            ))}
            {l.leaders.funnel.without.map(([name, n]) => (
              <Row key={`без ${name}`} title={`Без правила «${name}»`} value={String(n)}
                   sub="столько было бы трейдеров, если снять только его" />
            ))}
          </Card>
        </>
      ) : null}

      <SectionTitle>Статистика реальной торговли</SectionTitle>
      <Card pad={false}>
        <LiveStatsRows s={s} />
      </Card>
      {l.equity_curve.length > 1 ? (
        <Card><TrendChart values={l.equity_curve.map((p) => p[1])} /></Card>
      ) : null}

      {l.trades.length ? (
        <>
          <SectionTitle>Сделки бота</SectionTitle>
          <Card pad={false}>
            <TradeRows trades={l.trades} limit={30} />
          </Card>
        </>
      ) : null}

      {l.events.length ? (
        <>
          <SectionTitle>Журнал бота</SectionTitle>
          <Card pad={false}>
            {[...l.events].reverse().slice(0, 10).map((e, i) => <Row key={i} title={e} wrap />)}
          </Card>
        </>
      ) : null}
    </>
  );
}

const ACCOUNT_ERRORS: Record<string, string> = {
  bad_name: "Имя — от 1 до 40 знаков",
  bad_key: "Ключ: три поля, латиница без пробелов, до 128 знаков",
  too_many: "Счетов друзей — не больше 500",
  not_found: "Такого счёта уже нет — обновите вкладку",
  busy: "Сначала «Стоп» и дождитесь, пока бот закроет позиции на его счёте",
  no_write: "Сервер не может сохранить: нет записи в каталог модуля",
  service_down: "Служба торговли не работает — ключ не отправлен (он лежал бы открытым, пока её нет)",
  no_vault: "Ключ друга не отправлен: на сервере нет ключа хранилища. Один раз выполните на сервере "
    + "sudo bash /home/vadymdota2/WhaleScanner/tools/autotrade-install.sh — ваш ключ OKX он не тронет",
};

/** Поля ключа OKX (права — только «Торговля»): уходят только на сервер, назад не приходят. */
function KeyFields({ value, set }: { value: Record<string, string>; set: (v: Record<string, string>) => void }) {
  return (
    <>
      {([["key", "API key"], ["secret", "Secret key"], ["passphrase", "Passphrase"]] as const).map(([f, label]) => (
        <input key={f} className="find mono" type="password" autoComplete="off" spellCheck={false}
               autoCapitalize="none" placeholder={label} aria-label={label} maxLength={128}
               value={value[f] ?? ""} onChange={(e) => set({ ...value, [f]: e.target.value.trim() })} />
      ))}
    </>
  );
}

/** Счета друзей (правило владельца 01.12.2026): те же сделки от капитала каждого;
 *  у каждого свой «Старт»/«Стоп»; ключи вписывает владелец, друзья вкладку не видят. */
const FRIENDS_MAX = 500;   // как на сервере (wt_autotrade.ACCOUNTS_MAX)
const FRIENDS_PAGE = 30;   // показываем по 30: до 500 строк с кнопками — не разом

function Friends({ list, onReply }: { list: AtAccount[]; onReply: (r: AutotradeReply) => void }) {
  const [form, setForm] = useState<Record<string, string> | null>(null);
  const [rekey, setRekey] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [find, setFind] = useState("");
  const [shown, setShown] = useState(FRIENDS_PAGE);
  // Подтверждение — второй кнопкой во вкладке (window.confirm в части клиентов Telegram нет):
  // первое нажатие «взводит» на 5 секунд, второе — делает.
  const [arm, setArm] = useState("");
  // Развёрнутые друзья (статистика и история под строкой друга).
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const toggle = (id: string) => setOpen((o) => {
    const n = new Set(o);
    if (n.has(id)) n.delete(id);
    else n.add(id);
    return n;
  });
  useEffect(() => {
    if (!arm) return;
    const id = setTimeout(() => setArm(""), 5000);
    return () => clearTimeout(id);
  }, [arm]);
  const sure = (what: string, go: () => void) => {
    if (arm === what) {
      setArm("");
      go();
    } else setArm(what);
  };
  const send = (op: "add" | "key" | "start" | "stop" | "remove" | "start_all" | "stop_all", body: Record<string, string>,
                done: string) => {
    setBusy(true);
    void autotradeAccount(op, body).then((r) => {
      setBusy(false);
      if (!r?.ok) {
        const why = (r as { error?: string } | null)?.error ?? "";
        toast(ACCOUNT_ERRORS[why] ?? "Нет связи с сервером", "err");
        return;
      }
      setForm(null);
      setRekey("");
      onReply(r);
      toast(done);
    });
  };
  // Отмена — форма и вписанный ключ стираются из памяти вкладки.
  const cancel = () => {
    setForm(null);
    setRekey("");
  };
  const keyOk = (v: Record<string, string>) => ["key", "secret", "passphrase"].every((f) => (v[f] ?? "").length > 0);
  const q = find.trim().toLowerCase();
  const hits = q ? list.filter((a) => a.name.toLowerCase().includes(q)) : list;
  const on = list.filter((a) => a.on).length;
  const bad = list.filter((a) => a.error).length;
  const total = list.reduce((x, a) => x + a.net, 0);
  const equity = list.reduce((x, a) => x + (a.equity ?? 0), 0);
  return (
    <>
      <SectionTitle>Счета друзей</SectionTitle>
      <Card>
        {list.length ? (
          <>
            <Row title={`Друзей: ${list.length}`} value={`включено ${on}`} {...(on ? { tone: "up" as const } : {})} wrap
                 sub={`капитал ${usd(equity)} · итог ${usd(total, true)}${bad ? ` · с ошибкой ${bad}` : ""}`} />
            <div className="at-switch">
              <Action kind="primary" disabled={busy || on === list.length}
                      onClick={() => sure("start_all", () => send("start_all", {}, "Включено всем друзьям"))}>
                {arm === "start_all" ? `Точно всем (${list.length})?` : "Старт всем"}
              </Action>
              <Action kind="danger" disabled={busy || on === 0}
                      onClick={() => send("stop_all", {}, "Остановлено всем друзьям")}>Стоп всем</Action>
            </div>
            {list.length > 8 ? (
              <input className="find" placeholder="Поиск по имени" aria-label="Поиск друга" value={find}
                     onChange={(e) => { setFind(e.target.value); setShown(FRIENDS_PAGE); }} />
            ) : null}
          </>
        ) : <Row title="Друзей нет" wrap sub="Добавьте ключ OKX друга — бот будет делать на его счёте те же сделки от его капитала" />}
        {q && !hits.length ? <Row title="Никого не нашли" sub={`по «${find.trim()}»`} /> : null}
        {hits.slice(0, shown).map((a) => (
          <div key={a.id} className="at-acc">
            <Row title={a.name} value={a.on ? "Включён" : "Остановлен"} tone={a.on ? "up" : "dn"} wrap
                 sub={a.error ? a.error
                   : `${a.alive ? "на связи" : "ключ проверяется"}${a.simulated ? " · демо-счёт" : ""}`
                     + `${a.equity !== null ? ` · капитал ${usd(a.equity)}` : ""} · позиций ${a.opens}`
                     + ` · сделок ${a.trades}, итог ${usd(a.net, true)}`} />
            <div className="at-switch">
              <Action kind="primary" disabled={busy || a.on} onClick={() => send("start", { id: a.id }, `${a.name}: включено`)}>Старт</Action>
              <Action kind="danger" disabled={busy || !a.on} onClick={() => send("stop", { id: a.id }, `${a.name}: остановлено`)}>Стоп</Action>
              <Action kind="ghost" onClick={() => toggle(a.id)}>{open.has(a.id) ? "Скрыть" : "Статистика"}</Action>
            </div>
            {open.has(a.id) ? <FriendDetail id={a.id} stamp={`${a.trades}:${a.opens}:${a.net}`} /> : null}
            {rekey === a.id && form ? (
              <>
                <KeyFields value={form} set={setForm} />
                <div className="at-switch">
                  <Action kind="primary" disabled={busy || !keyOk(form)}
                          onClick={() => send("key", { id: a.id, ...form }, "Ключ отправлен — служба проверит его за минуту; до того работает прежний")}>
                    Сохранить ключ
                  </Action>
                  <Action kind="ghost" disabled={busy} onClick={cancel}>Отмена</Action>
                </div>
              </>
            ) : (
              <div className="at-switch">
                <Action kind="ghost" disabled={busy} onClick={() => { setRekey(a.id); setForm({}); }}>Заменить ключ</Action>
                <Action kind={arm === `rm:${a.id}` ? "danger" : "ghost"} disabled={busy || a.on || a.opens > 0}
                        onClick={() => sure(`rm:${a.id}`, () => send("remove", { id: a.id }, "Счёт удалён, ключ стёрт"))}>
                  {arm === `rm:${a.id}` ? "Точно удалить?" : "Удалить"}
                </Action>
              </div>
            )}
          </div>
        ))}
        {hits.length > shown ? (
          <Action kind="ghost" onClick={() => setShown((n) => n + FRIENDS_PAGE)}>
            {`Показать ещё (${hits.length - shown})`}
          </Action>
        ) : null}
        {form && !rekey ? (
          <>
            <input className="find" placeholder="Имя друга" aria-label="Имя друга" maxLength={40}
                   value={form["name"] ?? ""} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <KeyFields value={form} set={setForm} />
            <Row title="Ключ OKX друга" wrap
                 sub="Права — только «Торговля» (без вывода: такой бот не примет), привязка к IP сервера. Ключ уходит только на сервер, там хранится зашифрованным и сюда не возвращается. Новый счёт — остановлен: торговля — после «Старт»." />
            <div className="at-switch">
              <Action kind="primary" disabled={busy || !(form["name"] ?? "").trim() || !keyOk(form)}
                      onClick={() => send("add", form, "Друг добавлен — служба проверит ключ за минуту")}>
                Сохранить
              </Action>
              <Action kind="ghost" disabled={busy} onClick={cancel}>Отмена</Action>
            </div>
          </>
        ) : list.length < FRIENDS_MAX ? (
          <Action kind="ghost" disabled={busy} onClick={() => { setRekey(""); setForm({}); }}>Добавить друга</Action>
        ) : null}
      </Card>
    </>
  );
}

/** Сохранённые трейдеры (правило владельца 03.12.2026): больше 3 сделок в плюс с нами —
 *  навсегда, мимо фильтров; наша статистика с каждым; удалить — только владелец, вручную. */
function Kept({ list, onReply }: { list: AtKept[]; onReply: (r: AutotradeReply) => void }) {
  const [arm, setArm] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!arm) return;
    const id = setTimeout(() => setArm(""), 5000);
    return () => clearTimeout(id);
  }, [arm]);
  const remove = (w: string) => {
    if (arm !== w) {
      setArm(w);   // первое нажатие — только «взвести» (window.confirm в части клиентов Telegram нет)
      return;
    }
    setArm("");
    setBusy(true);
    void autotradeKeptRemove(w).then((r) => {
      setBusy(false);
      if (!r?.ok) {
        toast((r as { error?: string } | null)?.error === "no_write" ? "Сервер не может сохранить" : "Нет связи с сервером", "err");
        return;
      }
      onReply(r);
      toast("Трейдер удалён из сохранённых — дальше его отбирают фильтры");
    });
  };
  const total = list.reduce((x, k) => x + k.pnl, 0);
  return (
    <>
      <SectionTitle>Сохранённые трейдеры</SectionTitle>
      <Card pad={false}>
        {list.length ? (
          <Row title={`Сохранено: ${list.length}`} value={usd(total, true)} tone={total >= 0 ? "up" : "dn"} wrap
               sub="больше 3 сделок в плюс с нами — копируем всегда, фильтры их не убирают; удалить — только вручную" />
        ) : (
          <Row title="Сохранённых пока нет" wrap
               sub="трейдер, с которым у счёта будет больше 3 сделок в плюс, сохранится здесь навсегда — мимо фильтров" />
        )}
        {list.map((k) => (
          <div key={k.wallet} className="at-acc">
            <Row title={wal(k.wallet)} value={usd(k.pnl, true)} tone={k.pnl >= 0 ? "up" : "dn"} wrap
                 sub={`${deals(k.trades)} с нами, в плюс ${k.wins} (${pct((100 * k.wins) / Math.max(1, k.trades), 0, false)})`
                   + ` · ${k.accounts > 1 ? `на ${k.accounts} счетах` : "на одном счёте"} · с ${when(k.since)}`} />
            <Action kind={arm === k.wallet ? "danger" : "ghost"} disabled={busy} onClick={() => remove(k.wallet)}>
              {arm === k.wallet ? "Точно удалить?" : "Удалить"}
            </Action>
          </div>
        ))}
      </Card>
    </>
  );
}

/** Вкладка: кнопки «Старт»/«Стоп» и пересчёт, реальная торговля, бэктест. */
export function AutotradeScreen() {
  const [st, setSt] = useState<AutotradeReply | null>(null);
  const [failed, setFailed] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    void fetchAutotrade().then((r) => {
      if (!alive) return;
      if (r?.ok) setSt(r);
      else setFailed(true);
    });
    return () => {
      alive = false;
    };
  }, [tick]);

  // Пока вкладка открыта — свежее состояние раз в 30 секунд: «на связи», позиции,
  // итог, счета друзей и ход пересчёта (формы друзей при этом не сбрасываются).
  useEffect(() => {
    const id = setInterval(() => setTick((n) => n + 1), REFRESH_MS);
    return () => clearInterval(id);
  }, []);

  const [busy, setBusy] = useState(false);
  const flip = (on: boolean) => {
    setBusy(true);
    void (on ? autotradeStart() : autotradeStop()).then((r) => {
      setBusy(false);
      if (!r?.ok) {
        const why = (r as { error?: string } | null)?.error;
        toast(why === "no_write" ? "Сервер не может сохранить выбор: нет записи в каталог модуля" : "Нет связи с сервером", "err");
        return;
      }
      setSt(r);
      toast(on ? "Включено" : "Остановлено");
    });
  };

  const run = () => {
    void autotradeRun().then((r) => {
      if (!r?.ok) {
        toast((r as { error?: string } | null)?.error === "no_write" ? "Сервер не может записать запрос" : "Не вышло запустить", "err");
        return;
      }
      toast(r.started ? "Пересчёт запущен — обычно 5–30 минут, ход — в строке «Пересчёт»" : "Уже считается");
      setTick((n) => n + 1);
    });
  };

  if (failed) return <Frame title="Автоторговля"><Empty text="Нет доступа или нет связи с сервером" /></Frame>;
  if (!st) return <Frame title="Автоторговля"><Skeleton rows={6} /></Frame>;

  const b = st.backtest;
  return (
    <Frame title="Автоторговля" sub="Копирование трейдеров Hyperliquid · фьючерсы OKX">
      <Card>
        <Row title="Модуль" value={st.on ? "Включён" : "Остановлен"} tone={st.on ? "up" : "dn"}
             sub={st.on ? (st.live ? "Бот входит в сделки; ночью — пересчёт бэктеста" : "Ночной пересчёт идёт")
               : "Новых сделок нет; открытые позиции бот ведёт до выхода"} wrap />
        <div className="at-switch">
          <Action kind="primary" disabled={busy || st.on} onClick={() => flip(true)}>Старт</Action>
          <Action kind="danger" disabled={busy || !st.on} onClick={() => flip(false)}>Стоп</Action>
        </div>
        {st.live ? null : (
          <Row title="Реальная торговля не установлена" wrap
               sub="На сервере: sudo bash /home/vadymdota2/WhaleScanner/tools/autotrade-install.sh, затем ключ OKX в /etc/whale-autotrade.env" />
        )}
        <Row title="Пересчёт" sub={st.running ? `идёт с ${when(st.started * 1000)}${st.progress ? ` · ${st.progress}` : ""}`
               : `следующий ${when(st.next * 1000)}`}
             value={b ? when(b.generated_at * 1000) : "ещё не было"} valueSub="последний" wrap />
        {st.error ? <Row title="Сбой прошлого пересчёта" sub={st.error} tone="dn" wrap /> : null}
        <Action kind="ghost" disabled={st.running} onClick={run}>
          {st.running ? "Считается…" : "Пересчитать сейчас"}
        </Action>
      </Card>

      {st.live ? <Friends list={st.accounts ?? []} onReply={setSt} /> : null}

      {st.live ? <Kept list={st.kept ?? []} onReply={setSt} /> : null}

      {st.live ? <Live l={st.live} on={st.on} /> : null}

      {!b ? (
        <Empty text="Итога бэктеста ещё нет"
               hint="«Пересчитать сейчас» — и при «Стопе»: торговля не включается; обычно 5–30 минут." />
      ) : (
        <>
          <Overview s={b} />
          <Exits s={b} />
          <Active s={b} />
          <Card>
            <Row title={b.verdict ? "Правила окупаются" : "Правила пока не окупаются"} wrap tone={b.verdict ? "up" : "dn"}
                 sub={`Сделки трейдеров бота, наложенные на бота, за последние ${Math.round((b.period.to - b.period.from) / 86_400_000)} дн.; `
                   + `${b.verdict ? "критерий на последней четверти пройден" : "критерий на последней четверти не пройден"}.`} />
            <Row title="Критерий" wrap
                 sub={`на последней четверти: итог > 0, PF ≥ ${b.criteria.pf_ge}, сделок ≥ ${b.criteria.trades_ge}, просадка ≤ ${usd(b.criteria.max_dd_le)}`} />
            <Row title="Правила" wrap
                 sub={"сделки отобранных трейдеров, наложенные на бота, как будто он зашёл с каждым в каждую сделку: трейдеры — те же, что у бота сегодня (по их сделкам за 30 дней до текущих суток, и сохранённые), за период — все их сделки; отбор: винрейт от 98 %, ROI от 10 % (5–200 сделок; торгуют от 14 дней в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов, счёт в убытке пополняли не больше 2 раз, в убыточную позицию доливали не больше 3 раз), позиции закрыты полностью в течение 7 дней; "
                   + "сделки из базы на нашей модели: каждая его новая позиция — наша (кроме неликвидной крипты: оборот OKX за прошлые сутки меньше 10 млн $), по его цене в момент его сделки; у каждого трейдера — своё стойло (треть капитала), все его позиции — в нём, в его пропорциях, вместе не больше стойла: кросс — его капитал — половина стойла (вторая — запас), изолированная — его доля капитала (до половины стойла) и плечо (до 5×); каждый его долив (пока маржа позиции меньше половины стойла) и каждое частичное закрытие — по его цене, закрыл 90 % и больше — закрываем всё по его цене; он ликвидирован — выходим по его цене; "
                   + "своей ликвидации нет — выходим с ним, а на кроссе — и по стоп-крану (убыток его копий больше половины стойла + 10 %); каждая сделка — тейкер; затраты — комиссия OKX и фандинг. Живой бот видит позицию на опросе по кругу, ждёт цену не хуже 0,8 % до 10 минут и ведёт не больше 3 трейдеров разом"} />
            {b.leaders.days.length ? (
              <Row title="Трейдеров" wrap value={`${b.leaders.days[b.leaders.days.length - 1]![1]}`}
                   sub={`как у бота на сутки ${when(b.leaders.days[b.leaders.days.length - 1]![0])} — их сделки наложены на бота`} />
            ) : null}
            <Row title="Сигналы в повторе" wrap sub={skipsLine(b.skips)} />
            <Row title="Данные" wrap
                 sub={`${b.data.signals} сигналов; цены — только из базы (сделки Hyperliquid); с OKX — только ставки фандинга: запросов ${b.data.requests}${b.data.errors ? `, сбоев ${b.data.errors}` : ""}; `
                   + `маржа — ${b.sizing.margin_mode === "cross" ? "кросс (его капитал — половина стойла)" : "изолированная"}, плечо до ${b.sizing.leverage}×, стойло — ${b.sizing.slot_pct}% капитала, доливы — пока маржа позиции меньше ${b.sizing.max_margin_pct}% стойла; `
                   + `каждая сделка — тейкер: комиссия ${b.sizing.fee_taker_pct}% за сторону; `
                   + `фандинг ${usd(-b.funding, true)} (уже в итогах)`} />
          </Card>

          <SectionTitle>Последняя четверть периода</SectionTitle>
          <Card><StatsRows s={b.last} /></Card>
          <SectionTitle>Первые три четверти</SectionTitle>
          <Card><StatsRows s={b.first} /></Card>

          {b.equity.length > 1 ? (
            <>
              <SectionTitle>Капитал на всём периоде</SectionTitle>
              <Card>
                <TrendChart values={b.equity.map((p) => p[1])} />
              </Card>
            </>
          ) : null}

          <Groups title="Наш итог по трейдерам" rows={b.by_wallet} label={wal} />
          <Leaders title="Трейдеры бэктеста (как у бота сегодня)" rows={b.leaders.last} />
          <Groups title="По бумагам" rows={b.by_coin} />

          {b.trades.length ? (
            <>
              <SectionTitle>Последние сделки модели</SectionTitle>
              <Card pad={false}>
                {[...b.trades].reverse().slice(0, 30).map((t, i) => (
                  <Row key={i} title={`${t.coin} · ${t.side > 0 ? "лонг" : "шорт"}`}
                       sub={`${when(t.entry)} по ${price(t.px_in)} → ${t.why === "открыта" ? "ещё открыта"
                         : `${when(t.exit)} по ${price(t.px_out)} · ${t.why}`} · ${Math.round(t.held_h)} ч`
                         + ` · трейдер ${wal(t.wallet)}`}
                       value={usd(t.usd, true)} tone={t.usd >= 0 ? "up" : "dn"} valueSub={pct(t.pct, 2)} />
                ))}
              </Card>
            </>
          ) : null}
        </>
      )}
    </Frame>
  );
}
