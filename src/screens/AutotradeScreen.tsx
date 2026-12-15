/**
 * «Автоторговля» — закрытая вкладка владельца: копирование трейдеров
 * Hyperliquid на фьючерсах OKX (крипта, акции, металлы).
 *
 * Видит её только владелец: пункт меню показывается по `me.owner`, а данные
 * сервер отдаёт лишь по подписи Telegram владельца — остальным 404, как у
 * несуществующего адреса (wt_autotrade.py, whale_api.py). Тексты — по-русски
 * и в словарь не вынесены: это служебный экран одного человека.
 *
 * Здесь — реальная торговля (служба whale-autotrade): «Старт»/«Стоп», счета
 * друзей, сохранённые трейдеры, кандидаты и бан, позиции, статистика и
 * сделки. Бэктеста нет — удалён 06.12.2026.
 */
import { useEffect, useState } from "react";
import { Frame } from "./Screen";
import { Action, Card, Row, SectionTitle, Skeleton } from "../components/ui";
import { TrendChart } from "../components/Chart";
import { autotradeAccount, autotradeBitget, autotradeKeptAdd, autotradeKeptBan, autotradeKeptRemove, autotradeStart, autotradeStop, fetchAutotradeAccount, fetchAutotradeTrader } from "../lib/api";
import { RULES_TEXT, ageText, agoText, lapText, ruleHint, shortInst, skipsLine } from "../lib/autotrade";
import { pct, usd } from "../lib/format";
import { toast } from "../components/Toast";
import type { AtAccount, AtAccountDetail, AtKept, AtLive, AtLiveOpen, AtLiveStats, AtLiveTrade,
  AtTraderDetail, AutotradeReply } from "../lib/types";
import { CandActs, Leaders, LoadFailed, LostRow, cardVerdict, cardWindow, deals, keptCardText, keptCheckText, keptPassed, liqText, pf, price, useAutotrade, wal, when } from "./autotradeUi";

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
         sub={`вход ${when(op.opened)} по ${price(op.px)} · сейчас ${op.mark ? price(op.mark) : "—"} · ${liqText(op)}`
           + ` · ${usd(op.notional)}${op.lev ? ` · плечо ${op.lev}×` : ""}`
           + `${op.td === "isolated" ? " · изолированная" : op.td === "cross" ? " · кросс" : ""}`
           + ` · трейдер ${wal(op.wallet ?? "")}${op.exit_why ? ` · закрываем: ${op.exit_why}` : ""}`}
         value={op.upl !== undefined ? usd(op.upl, true) : "—"} tone={(op.upl ?? 0) >= 0 ? "up" : "dn"} />
  );
}

/** Число из профиля трейдера: нет — «—». */
const n2 = (v: number | undefined, f: (x: number) => string = String): string => (v === undefined ? "—" : f(v));
const PERIODS: Record<string, string> = {
  day: "Сутки", week: "Неделя", month: "Месяц", allTime: "Всё время",
  perpDay: "Сутки, фьючерсы", perpWeek: "Неделя, фьючерсы", perpMonth: "Месяц, фьючерсы", perpAllTime: "Всё время, фьючерсы",
};
const DEXES: Record<string, string> = { main: "Фьючерсы (основная площадка)", xyz: "Акции и золото (xyz)" };

/** Разворот трейдера (правило владельца 06.12.2026: «вся информация о трейдере»):
 *  из отбора (его позиции за полгода в базе бота), сейчас (обычный опрос), профиль
 *  Hyperliquid (служба снимает раз в сутки) и наши сделки с ним. */
function TraderDetail({ wallet }: { wallet: string }) {
  const [d, setD] = useState<AtTraderDetail | "load" | "err" | "gone">("load");
  useEffect(() => {
    let alive = true;
    void fetchAutotradeTrader(wallet).then((r) => {
      if (alive) setD(r === null ? "err" : r.ok ? r : "gone");
    });
    return () => { alive = false; };
  }, [wallet]);
  if (d === "load") return <Row title="Загружается…" />;
  if (d === "err") return <Row title="Не загрузилось" tone="dn" sub="нет связи с сервером — откройте ещё раз" />;
  if (d === "gone") return <Row title="О трейдере пока ничего нет" wrap sub="служба ещё не опросила его — откройте позже" />;
  const c = d.card, p = d.profile, now = d.now;
  const winPct = c && c.trades ? pct(100 * (c.wins ?? 0) / c.trades, 0, false) : "—";
  return (
    <div className="at-detail">
      <Row title="Кошелёк" wrap sub={d.wallet} />
      {c ? (
        <Row title={c.day !== undefined ? `Отбор: его позиции ${cardWindow(c)}, по сделкам с Hyperliquid` : "Отбор: его позиции за 180 дней (база бота)"}
             wrap value={n2(c.pnl, (x) => usd(x, true))} tone={(c.pnl ?? 0) >= 0 ? "up" : "dn"}
             sub={`позиций ${n2(c.entries)} в ${n2(c.days)} разных сутках; ${n2(c.trades)} закрытий, в плюс ${n2(c.wins)} (винрейт ${winPct}); `
               + `умение ${n2(c.dsr, (x) => pct(x, 0, false))} (Шарп за день ${n2(c.sr, (x) => x.toFixed(3))}); `
               + `ход в его пользу ${n2(c.edge, (x) => pct(x, 2))} за позицию; ROI ${n2(c.roi, (x) => pct(x, 1))}; `
               + `профит-фактор ${c.minus ? ((c.plus ?? 0) / c.minus).toFixed(2) : "∞"} `
               + `(плюсы ${n2(c.plus, (x) => usd(x))}, минусы ${n2(c.minus, (x) => usd(x))}); `
               + `худшая позиция ${n2(c.worst, (x) => `−${pct(x, 1, false)} капитала`)}; коротких (до 20 минут) ${n2(c.short, (x) => pct(x, 0, false))}; `
               + (c.deposits !== undefined ? `пополнений счёта за окно ${n2(c.deposits)} (по истории счёта Hyperliquid); ` : "")
               + `доливал в минус в ${n2(c.down)} позициях; оборот ${n2(c.turn)} капитала в сутки; самая долгая позиция ${n2(c.hold_h)} ч; `
               + `ликвидаций ${n2(c.liq)}; пополнял счёт в убытке ${n2(c.deps)} раз; капитал на начале окна ${n2(c.acct, (x) => usd(x))}; `
               + `первая сделка окна ${n2(c.first, when)}; последняя ${n2(c.last, when)}`} />
      ) : null}
      {c?.fails ? (
        <Row title={c.fails.length ? "Не прошёл бы отбор" : c.unsure?.length ? "Прошёл бы проверяемые правила" : "Прошёл бы отбор"}
             tone={c.fails.length ? "dn" : "up"} wrap
             sub={cardVerdict(c) + (c.day ? ` · на сутки ${dayYear(c.day)}` : "")} />
      ) : null}
      {now ? (
        <>
          <Row title={`Сейчас на Hyperliquid (опрос ${when(now.at)})`} value={usd(now.acct)}
               sub={`капитал; позиций ${now.pos.length}`} />
          {now.pos.map(([coin, sz, entry, lev, margin, cross, upl, liq, value]) => (
            <Row key={`now:${coin}`} wrap title={`${coin} · ${sz > 0 ? "лонг" : "шорт"} ${Math.abs(sz)}`}
                 sub={`вход ${price(entry)} · плечо ${lev}× ${cross ? "кросс" : "изолированная"} · маржа ${usd(margin)} · стоимость ${usd(value)}`
                   + (liq > 0 ? ` · ликвидация ${price(liq)}` : "")}
                 value={usd(upl, true)} tone={upl >= 0 ? "up" : "dn"} />
          ))}
        </>
      ) : null}
      {p ? (
        <>
          <Row title={`Профиль Hyperliquid (снят ${when(p.at)}, раз в сутки)`} wrap
               sub={"всё, что Hyperliquid отдаёт о кошельке"
                 + (p.first ? `; первая фьючерсная сделка — ${when(p.first)}, ${ageText(p.first, Date.now())}` : "")} />
          {Object.entries(p.perp).map(([dex, st]) => (
            <Row key={`perp:${dex}`} title={DEXES[dex] ?? dex} value={n2(st.acct, (x) => usd(x))} wrap
                 sub={`позиций на ${n2(st.ntl, (x) => usd(x))} · маржа ${n2(st.margin, (x) => usd(x))} · можно вывести ${n2(st.withdrawable, (x) => usd(x))}`} />
          ))}
          <Row title="Спот" wrap sub={p.spot.length ? p.spot.map(([coin, total, hold, ntl]) =>
            `${coin} ${total}${hold ? ` (в ордерах ${hold})` : ""}${ntl ? `, вложено ${usd(ntl)}` : ""}`).join(" · ") : "пусто"} />
          {p.stake["delegated"] ? <Row title="Стейкинг HYPE" value={String(p.stake["delegated"])}
                                       sub={`не в стейкинге ${n2(p.stake["undelegated"])} · выводится ${n2(p.stake["totalPendingWithdrawal"])}`} /> : null}
          {Object.entries(p.portfolio).map(([k, x]) => (
            <Row key={`port:${k}`} title={PERIODS[k] ?? k} value={n2(x.pnl, (v) => usd(v, true))} tone={(x.pnl ?? 0) >= 0 ? "up" : "dn"}
                 sub={`итог за период · капитал ${n2(x.acct, (v) => usd(v))} · оборот ${n2(x.vlm, (v) => usd(v))}`} />
          ))}
          <Row title="Последние фьючерсные сделки на Hyperliquid" wrap value={n2(p.fills.pnl, (v) => usd(v, true))} tone={(p.fills.pnl ?? 0) >= 0 ? "up" : "dn"}
               sub={`${n2(p.fills.n)} сделок (${n2(p.fills.from, when)} — ${n2(p.fills.to, when)}; спот не в счёт): закрытий ${n2(p.fills.closes)}, `
                 + `в плюс ${n2(p.fills.wins)} (винрейт ${n2(p.fills.win_pct, (v) => pct(v, 1, false))})`
                 + (p.fills.plus !== undefined && p.fills.minus !== undefined
                   ? `; профит-фактор ${pf(p.fills.minus > 0 ? p.fills.plus / p.fills.minus : null)} (плюсы ${usd(p.fills.plus)}, минусы ${usd(p.fills.minus)})` : "")
                 + `; комиссии ${n2(p.fills.fees, (v) => usd(v))}, `
                 + `оборот ${n2(p.fills.volume, (v) => usd(v))}, ликвидаций ${n2(p.fills.liq)}`
                 + (p.fills.coins.length ? `; чаще всего: ${p.fills.coins.map(([coin, k, pnl]) => `${coin} ${k} (${usd(pnl, true)})`).join(", ")}` : "")} />
          {Object.values(p.perp).flatMap((st) => st.pos).map(([coin, sz, entry, value, upl, roe, liq, cross, lev, margin, fund]) => (
            <Row key={`pos:${coin}`} wrap title={`${coin} · ${sz > 0 ? "лонг" : "шорт"} ${Math.abs(sz)}`}
                 sub={`вход ${price(entry)} · стоимость ${usd(value)} · плечо ${lev}× ${cross ? "кросс" : "изолированная"} · маржа ${usd(margin)}`
                   + ` · доходность маржи ${pct(roe, 1)}${liq > 0 ? ` · ликвидация ${price(liq)}` : ""} · фандинг ${usd(fund, true)}`}
                 value={usd(upl, true)} tone={upl >= 0 ? "up" : "dn"} />
          ))}
          <Row title={`Открытые ордера и стопы: ${p.orders.length}`} wrap
               sub={p.orders.length ? p.orders.map(([coin, s, sz, px, trig, kind, reduce]) =>
                 `${coin} ${s === "buy" ? "покупка" : "продажа"} ${sz} · ${kind || "лимит"}${px ? ` · цена ${price(px)}` : ""}`
                 + `${trig ? ` · срабатывание ${price(trig)}` : ""}${reduce ? " · только закрытие" : ""}`).join("; ") : "нет"} />
        </>
      ) : <Row title="Профиль Hyperliquid ещё не снят" wrap sub="служба снимает его раз в сутки и сразу при смене фильтра (сохранённым и новым кандидатам), по одному трейдеру в минуту (и при «Стопе»): сначала сохранённых, потом кандидатов; забаненным — нет" />}
      {d.kept ? <Row title="Сохранённый трейдер" wrap value={usd(d.kept.pnl, true)} tone={d.kept.pnl >= 0 ? "up" : "dn"}
                     sub={`с нами ${d.kept.trades} сделок, в плюс ${d.kept.wins} (все счета)`} /> : null}
      <Row title="С нами на вашем счёте" value={usd(d.ours.net, true)} tone={d.ours.net >= 0 ? "up" : "dn"}
           sub={d.ours.trades ? `${d.ours.trades} сделок, в плюс ${d.ours.wins}` : "сделок с ним пока нет"} />
      <TradeRows trades={d.trades} limit={10} />
    </div>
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

function Live({ l, on, saved, banned, onSave, onBan }: {
  l: AtLive; on: boolean; saved: ReadonlySet<string>; banned: ReadonlySet<string>; onSave: (w: string) => void; onBan: (w: string) => void;
}) {
  const s = l.stats;
  const opens = l.opens;
  const mine = new Set(opens.map((o) => o.inst));
  const manual = l.positions.filter((p) => !mine.has(p.instId));
  // Кандидаты и сохранённые — разные списки (правило владельца 06.12.2026): сохранённый — только в своём.
  const cands = l.leaders ? l.leaders.top.filter((t) => !saved.has(t.wallet)) : [];
  const inSaved = l.leaders ? l.leaders.top.length - cands.length : 0;
  // Не прошедшие сверку — тоже можно сохранить или забанить (15.12.2026); сохранённый — в своём списке,
  // забаненный — сразу нет (служба вычеркнет его в течение минуты).
  const shown = (w: string) => !saved.has(w) && !banned.has(w);
  const hlOut = (l.leaders?.hl_out ?? []).filter((o) => shown(o.wallet));
  const nearOut = (l.leaders?.near_out ?? []).filter((o) => shown(o.wallet));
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
          <Row title="Отобрано фильтром на сутки" value={String(l.leaders.count)} tone={l.leaders.count > 0 ? "up" : "dn"} wrap
               sub={`${RULES_TEXT} — из ${l.leaders.wallets} трейдеров с закрытиями; список — раз в сутки`
                 + `; торгуем только с сохранёнными — ${l.leaders.kept ?? 0}: лучших из кандидатов сохраняете вы`
                 + (inSaved ? `; из отобранных уже в сохранённых ${inSaved} — они в своём списке, не в кандидатах` : "")
                 + (l.leaders.banned ? `; в бане ${l.leaders.banned} — их не опрашиваем и не показываем` : "")} />
        ) : null}
        {l.scan ? (
          <Row title="Опрос сохранённых" value={lapText(l.scan.wallets)} wrap {...(l.scan.ok ? {} : { tone: "dn" as const })}
               sub={wsText(l.scan.ws) + `прямо с Hyperliquid по кругу, пять трейдеров в минуту (основная площадка и xyz) — входы только по Hyperliquid, не по базе бота: `
                 + (l.scan.wallet ? `последний — ${wal(l.scan.wallet)} ${when(l.scan.at)}` : l.scan.ws?.on ? "в круге никого — все сохранённые на сокете или с открытыми копиями" : "в круге никого — все сохранённые с открытыми копиями")
                 + (l.scan.hot ? `; с открытыми копиями — ${l.scan.hot}: мимо круга, каждые 30 с (тот же ответ ведёт и копии)` : "")
                 + (l.scan.ok ? "" : " — Hyperliquid не ответил, дальше по кругу")} />
        ) : null}
        {l.error ? <Row title="Ошибка" sub={l.error} tone="dn" wrap /> : null}
        {l.key_problem ? (
          <Row title="OKX не принимает ордера бота" tone="dn" wrap
               sub={`${l.key_problem}. Сигналы есть — дело в правах ключа; бумаги не исключаются, бот проверяет снова раз в 30 минут.`} />
        ) : null}
        <Row title="Капитал счёта" value={l.equity != null ? usd(l.equity) : "—"}
             sub={`копирование трейдеров: торгуем только с сохранёнными (их выбираете вы из кандидатов — отобранных фильтром — или добавляете по адресу); фильтр: ${RULES_TEXT}; список — раз в сутки; забаненных вами кандидатов не показываем и не опрашиваем; `
               + "сигналы — только с Hyperliquid: сделки первых 10 сохранённых по номеру — по сокету сразу, остальных — по кругу, пять в минуту (сокет без связи — по кругу все; база бота — только для отбора трейдеров); три стойла по трети капитала, одно — на трейдера, по одной позиции на бумагу: трейдер открыл позицию — бот занимает свободное стойло (его следующие позиции — в том же стойле, вместе не больше стойла) и входит в ту же сторону рыночным ордером, когда цена не хуже 0,7 % от его цены входа (цена хуже — ждём до 10 минут за всеми трейдерами сразу); неликвидную крипту не берём — оборот монеты на OKX за сутки от 3 млн $, а вход по рынку — не больше 0,1 % этого оборота (больше — урезаем; акции и золото xyz — без этого правила); для сигнала стойло — как весь депозит: маржа — как у него: изолированная — та же доля стойла, какую он вложил в позицию от своего капитала, но не больше половины стойла, плечо — его, но не выше 5× (он доложил маржу в позицию — докладываем и мы, до половины стойла); кросс — и у нас кросс, а весь его капитал — половина стойла (вторая — запас против ликвидации; позиция — половина стойла × его позиция / его капитал, не больше 5 стойл; ликвидацию держит весь счёт); последняя его сделка в стойле закрылась — стойло свободно; держим, сколько держит он (выхода по времени нет); "
               + "дальше — как он: долил — доливаем в его пропорции, пока маржа позиции меньше половины её стойла (дальше не усредняем), закрыл часть — закрываем ту же долю; доливы и частичные закрытия — лимитным ордером по своей стороне стакана (комиссия мейкера меньше), не исполнился за 20 секунд — переставляем по новой цене, пока не исполнится; закрыл 90 % позиции и больше — закрываем всё (копия в плюсе — сначала лимитом по своей стороне стакана до 20 с, остаток и копия в минусе — по рынку); зеркало по времени: его позиция — раз в 30 секунд с Hyperliquid, его тейки и стопы повторяем сразу, как сработали; своего тейка и стопа нет; стоп-кран: убыток всех кросс-копий трейдера больше половины стойла + 10 % (столько дала бы его полная ликвидация) — зеркало сломано, закрываем их по рынку; вы удалили или забанили трейдера, а его копия у счёта открыта — ведём её до конца, новых его позиций не берём"} />
      </Card>

      <SectionTitle>{`Позиции бота: ${opens.length}`}</SectionTitle>
      <Card pad={false}>
        {opens.map((op) => [
          <Row key={op.inst} wrap title={`${op.slot !== undefined ? `Стойло ${op.slot + 1} · ` : ""}${shortInst(op.inst)} · ${op.side > 0 ? "лонг" : "шорт"}`}
               sub={`вход ${when(op.opened)} по ${price(op.px)} · сейчас ${op.mark ? price(op.mark) : "—"} · ${liqText(op)}`
                 + ` · трейдер ${wal(op.wallet ?? "")} · ${usd(op.notional)}${op.lev ? ` · плечо ${op.lev}×` : ""}`
                 + `${op.margin_pct ? ` · маржа ${op.margin_pct}% капитала${op.td === "isolated" ? " (изолированная)" : op.td === "cross" ? " (кросс: его капитал — половина стойла)" : ""}` : ""}`
                 + `${op.slot_cap ? ` · стойло ${usd(op.slot_cap)}` : ""}`}
               value={op.upl !== undefined ? usd(op.upl, true) : "—"} tone={(op.upl ?? 0) >= 0 ? "up" : "dn"} />,
          <Row key={`${op.inst}:exit`} title={op.exit_why ? (op.exit_maker ? "Закрываем лимитом" : "Закрываем по рынку") : "Выход"} wrap
               {...(op.exit_why || !op.wallet ? { tone: "dn" as const } : {})}
               sub={op.exit_why ? (op.exit_maker
                 ? `${op.exit_why} — копия в плюсе: бот закрывает позицию лимитом по своей стороне стакана (комиссия меньше), не исполнится за 20 с — остаток по рынку`
                 : `${op.exit_why} — бот закрывает позицию рыночным ордером`)
                 : !op.wallet ? "трейдер неизвестен (запись позиции потеряна) — вслед за ним её не ведём; бот её не закрывает — закройте её сами в OKX"
                 : `вместе с трейдером ${wal(op.wallet)}: его позицию проверяем раз в 30 секунд — сработал его тейк или стоп, закрыл часть, долил — `
                   + "мы так же: лимитом по стакану; закрыл — закрываем: копия в плюсе — сначала лимитом (до 20 с), в минусе — по рынку"} />,
        ])}
        {l.pending ? (
          <Row wrap title={`${shortInst(l.pending.inst)} · ${l.pending.side > 0 ? "лонг" : "шорт"} · вход`}
               sub={`рыночный ордер отправлен ${when(l.pending.at)} при цене ${price(l.pending.px)} — проверяем исполнение; биржа снимет без сделки — входа не будет`} />
        ) : null}
        {opens.length || l.pending ? null : <Row title="Позиций бота нет" sub="Ждём: сохранённый трейдер откроет позицию — бот входит с ним в свободное стойло (треть капитала): маржа — как у него (изолированная — его доля капитала от стойла, до половины, плечо — его до 5×; кросс — его капитал — половина стойла)" wrap />}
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

      {l.leaders ? <Leaders title={`Кандидаты — отобраны фильтром на сутки: ${Math.max(0, l.leaders.count - inSaved - (l.leaders.hl_out?.length ?? 0) + (l.leaders.hl_near ?? 0))} из ${l.leaders.wallets}`}
                            rows={cands} onSave={onSave} onBan={onBan}
                            {...(l.leaders.count ? { empty: candsEmpty(l.leaders.count, inSaved, l.leaders.hl_out?.length ?? 0) } : {})}
                            detail={(w) => <TraderDetail wallet={w} />} /> : null}
      {hlOut.length || nearOut.length ? (
        <>
          <SectionTitle>Не прошли сверку с Hyperliquid</SectionTitle>
          <Card pad={false}>
            {hlOut.map((o) => <HlOut key={`hl:${o.wallet}`} wallet={o.wallet} fails={o.fails} onSave={onSave} onBan={onBan} />)}
            {nearOut.map((o) => <HlOut key={`near:${o.wallet}`} wallet={o.wallet} fails={o.fails} rule={o.rule} onSave={onSave} onBan={onBan} />)}
          </Card>
        </>
      ) : null}
      {l.leaders?.funnel?.steps.length ? (
        <>
          <SectionTitle>Отбор трейдеров по шагам</SectionTitle>
          <Card pad={false}>
            {l.leaders.funnel.steps.map(([name, n], i) => (
              <Row key={name} title={name} value={String(n)} wrap
                   sub={i === 0 ? "за 180 дней до начала суток; пороги — сита базы, мягче сверки с Hyperliquid (она — строгая)"
                     : `${ruleHint(name)}осталось после этого правила и всех выше`} />
            ))}
            {l.leaders.funnel.without.map(([name, n]) => (
              <Row key={`без ${name}`} title={`Без правила «${name}»`} value={String(n)}
                   sub="столько было бы трейдеров, если снять только его" />
            ))}
            {l.leaders.hl_ok !== undefined ? (
              <Row title="Сверка с Hyperliquid — главная перед сохранением" value={String(l.leaders.hl_ok)} wrap
                   sub={`база бота — сито (её пороги можно ослабить), сверка — все правила по всем его сделкам и пополнениям счёта на `
                     + `Hyperliquid за 180 дней, строго, ничего не ослабляется: пройдена — всё проверено и всё прошёл; не прошёл `
                     + `или проверить нельзя — нет в кандидатах. Пройдена у ${l.leaders.hl_ok}`
                     + (l.leaders.hl_wait ? `, идёт у ${l.leaders.hl_wait}` : "")
                     + `, не пройдена у ${l.leaders.hl_out?.length ?? 0}`} />
            ) : null}
            {l.leaders.near_total ? (
              <Row title="Пограничные — найдены по полным сделкам Hyperliquid" value={String(l.leaders.hl_near ?? 0)} wrap
                   sub={`не прошли по базе одно правило о количестве данных (позиций, возраст, активность) — проверены всеми правилами `
                     + `по полным сделкам: из ${l.leaders.near_total} прошли ${l.leaders.hl_near ?? 0} — они в кандидатах с пометкой`
                     + (l.leaders.near_wait ? `; ещё проверяются ${l.leaders.near_wait}` : "")} />
            ) : null}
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

/** Почему кандидатов нет (13.12.2026: «все отобранные уже в сохранённых» писалось, и когда часть отсеяла сверка). */
function candsEmpty(count: number, saved: number, out: number): string {
  const why = [saved ? `${saved} уже в сохранённых` : "", out ? `${out} не прошли сверку с Hyperliquid — ниже, с причинами` : ""];
  return `Новых кандидатов нет: отобрано по базе ${count}${why.some(Boolean) ? ` — ${why.filter(Boolean).join(", ")}` : ""}`;
}

/** Свой счёт Bitget (правило владельца 14.12.2026: параллельно со своим OKX, сначала демо): свой
 *  «Старт»/«Стоп», бот, капитал, позиции и итог; те же сохранённые и правила, что на OKX. */
/** Портфель элитного трейдера Bitget (14–15.12.2026: параллельно со своим OKX; на Bitget — только копи-трейдинг,
 *  подписчики повторяют сделки бота; только кросс): свой «Старт»/«Стоп», состояние — как у своего OKX. */
function BitgetCard({ b, onReply }: { b: { on: boolean; live: AtLive | null }; onReply: (r: AutotradeReply) => void }) {
  const [busy, setBusy] = useState(false);
  const l = b.live;
  const flip = (on: boolean) => {
    setBusy(true);
    void autotradeBitget(on).then((r) => {
      setBusy(false);
      if (!r?.ok) {
        const why = (r as { error?: string } | null)?.error;
        toast(why === "no_bitget" ? "Портфель Bitget не подключён: ключ — в /etc/whale-autotrade.env на сервере"
          : why === "no_write" ? "Сервер не может сохранить выбор: нет записи в каталог модуля" : "Нет связи с сервером", "err");
        return;
      }
      onReply(r);
      toast(on ? "Портфель Bitget: включено" : "Портфель Bitget: остановлено");
    });
  };
  return (
    <>
      <SectionTitle>Bitget — элитный трейдер (подписчики повторяют сделки)</SectionTitle>
      <Card pad={false}>
        <Row title="Бот в портфеле элитного трейдера" wrap value={!l?.alive ? "не отвечает" : b.on ? "торгует" : "остановлен"}
             tone={l?.alive && b.on ? "up" : "dn"}
             sub={!l ? "служба ещё не записала состояние портфеля"
               : l.alive ? `на связи ${when(l.heartbeat)} · те же сохранённые и правила, что на OKX; только кросс-маржа и элитные `
                 + "бумаги Bitget; свой «Старт»/«Стоп»" + (b.on ? "" : " · «Старт портфеля» — чтобы входил в сделки")
                 : `последний сигнал жизни ${when(l.heartbeat)}`} />
        {l?.error ? <Row title="Ошибка" sub={l.error} tone="dn" wrap /> : null}
        {l ? <Row title="Капитал портфеля" value={l.equity != null ? usd(l.equity) : "—"} /> : null}
        {l ? <Row title={`Позиции бота в портфеле: ${l.opens.length}`} /> : null}
        {l?.opens.map((op) => <OpenRow key={op.inst} op={op} />)}
        {l ? <LiveStatsRows s={l.stats} /> : null}
        <div className="at-switch">
          <Action kind="primary" disabled={busy || b.on} onClick={() => flip(true)}>Старт портфеля</Action>
          <Action kind="danger" disabled={busy || !b.on} onClick={() => flip(false)}>Стоп портфеля</Action>
        </div>
      </Card>
    </>
  );
}

/** WebSocket Hyperliquid (правила владельца 15.12.2026): на связи — сделки первых 10 сохранённых по номеру видны
 *  сразу, по кругу — только остальные; нет связи — по кругу все; служба старее — ничего. */
function wsText(ws: { on: boolean; users: number; event: number } | undefined): string {
  if (!ws) return "";
  if (ws.on && !ws.users) return "Сокет Hyperliquid на связи, подтверждённых подписок пока нет — по кругу все; ";
  return ws.on
    ? `Сокет Hyperliquid на связи: сделки первых ${ws.users} по номеру видны сразу${ws.event ? ` (последняя — ${when(ws.event)})` : ""}; по кругу — только остальные, `
    : "Сокет Hyperliquid: нет связи — по кругу все; ";
}

/** Отсеянный по полным сделкам Hyperliquid (отобранный по базе или пограничный — rule: правило, которое он
 *  не прошёл по базе): почему, по нажатию — всё о нём (карточка по полным сделкам); сохранить или
 *  забанить — как кандидата (правило владельца 15.12.2026: решает владелец). */
function HlOut({ wallet, fails, rule, onSave, onBan }: {
  wallet: string; fails: string[]; rule?: string; onSave: (w: string) => void; onBan: (w: string) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="at-cand at-out">
      <Row title={`Сверка не пройдена: ${wal(wallet)}`} tone="dn" wrap onClick={() => setOpen((o) => !o)}
           sub={`${rule ? `пограничный — по базе не прошёл «${rule}»; ` : ""}по его сделкам на Hyperliquid: ${fails.join("; ")}`
             + (open ? " · скрыть" : " · нажмите — всё о нём")} />
      <CandActs wallet={wallet} onSave={onSave} onBan={onBan} />
      {open ? <TraderDetail wallet={wallet} /> : null}
    </div>
  );
}

/** Дата с годом: «3 окт. 2025 г.» (история трейдера бывает за годы). */
const dayYear = (ms: number) => new Date(ms).toLocaleDateString("ru-RU", { day: "numeric", month: "short", year: "numeric" });

/** Сохранённые трейдеры — торгуем только с ними (правило владельца 06.12.2026): владелец
 *  сохраняет лучших из кандидатов и удаляет, других правил нет; у каждого — всё о нём (разворот). */
function Kept({ list, onReply }: { list: AtKept[]; onReply: (r: AutotradeReply) => void }) {
  const [arm, setArm] = useState("");
  const [open, setOpen] = useState("");
  const [busy, setBusy] = useState(false);
  const [addr, setAddr] = useState("");
  // Добавить вручную (правило владельца 11.12.2026): адрес Hyperliquid или ссылка с ним — не только из кандидатов.
  const typed = /0x[0-9a-fA-F]{40}/.exec(addr)?.[0]?.toLowerCase() ?? "";
  const add = () => {
    if (!typed) {
      toast("Нужен адрес Hyperliquid: 0x и 40 знаков 0–9, a–f (можно ссылкой)", "err");
      return;
    }
    if (list.some((k) => k.wallet === typed)) {
      toast("Этот трейдер уже в сохранённых", "err");
      return;
    }
    setBusy(true);
    void autotradeKeptAdd(typed).then((r) => {
      setBusy(false);
      if (!r?.ok) {
        toast((r as { error?: string } | null)?.error === "no_write" ? "Сервер не может сохранить" : "Нет связи с сервером", "err");
        return;
      }
      setAddr("");
      onReply(r);
      toast("Трейдер сохранён — бот входит по его сигналам");
    });
  };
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
      toast("Трейдер удалён из сохранённых — новых входов по нему нет; открытую копию бот доведёт до конца");
    });
  };
  const total = list.reduce((x, k) => x + k.pnl, 0);
  return (
    <>
      <SectionTitle>Сохранённые трейдеры — торгуем только с ними</SectionTitle>
      <Card pad={false}>
        <div className="at-add">
          <input className="find mono" placeholder="Адрес 0x… или ссылка с ним" aria-label="Адрес трейдера"
                 autoComplete="off" spellCheck={false} maxLength={300} value={addr}
                 onChange={(e) => setAddr(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") add(); }} />
          <Action kind="primary" disabled={busy || !addr.trim()} onClick={add}>Добавить</Action>
        </div>
        {list.length ? (
          <Row title={`Сохранено: ${list.length}`} value={usd(total, true)} tone={total >= 0 ? "up" : "dn"} wrap
               sub={"бот входит только по их сигналам; добавить — по адресу выше или «В сохранённые» у кандидатов ниже, удалить — здесь; "
                 + "порядок — рейтинг по их фьючерсам на Hyperliquid за весь период: место по винрейту, по ROI и по профит-фактору, "
                 + "итог — по среднему из трёх (спот не в счёт); в чистом убытке (ROI ниже 0 или профит-фактор ниже 1) — после прибыльных"} />
        ) : (
          <Row title="Сохранённых пока нет — бот не входит" wrap
               sub="добавьте по адресу выше или откройте кандидатов ниже, посмотрите всё о каждом и сохраните лучших («В сохранённые»)" />
        )}
        {list.map((k) => (
          <div key={k.wallet} className="at-acc">
            <Row title={`${keptPassed(k.card) ? "✓ " : ""}${k.perp ? `#${k.perp.place} · ` : ""}${wal(k.wallet)}`} value={usd(k.pnl, true)} tone={k.pnl >= 0 ? "up" : "dn"} wrap
                 onClick={() => setOpen((o) => (o === k.wallet ? "" : k.wallet))}
                 sub={(k.perp ? `фьючерсы за всё время${k.perp.from ? ` (с ${dayYear(k.perp.from)})` : ""}: `
                   + `винрейт ${pct(k.perp.wr, 1, false)} (${k.perp.closes} закрытий) · ROI ${k.perp.roi === null ? "—" : pct(k.perp.roi, 1)}`
                   + ` · профит-фактор ${pf(k.perp.pf)}${k.perp.loss ? " · в чистом убытке — после прибыльных" : ""} · `
                   : "фьючерсы: рейтинг — после истории сделок (служба собирает её с Hyperliquid) · ")
                   + (k.trades ? `${deals(k.trades)} с нами, в плюс ${k.wins} (${pct((100 * k.wins) / Math.max(1, k.trades), 0, false)})`
                   + ` · ${k.accounts > 1 ? `на ${k.accounts} счетах` : "на одном счёте"}` : "сделок с нами пока нет")
                   + ` · сохранён с ${when(k.since)}`
                   + (open === k.wallet ? " · скрыть" : " · нажмите — всё о нём")}
                 sub2={`${[keptCheckText(k.card), keptCardText(k.card)].filter(Boolean).join(" · ")} · последняя его сделка — ${k.last ? agoText(k.last, Date.now()) : "нет данных"}`
                   + ` · ${k.first ? `${ageText(k.first, Date.now())} (от первой фьючерсной сделки)` : "возраст счёта — после профиля (служба снимает раз в сутки)"}`} />
            {open === k.wallet ? <TraderDetail wallet={k.wallet} /> : null}
            <Action kind={arm === k.wallet ? "danger" : "ghost"} disabled={busy} onClick={() => remove(k.wallet)}>
              {arm === k.wallet ? "Точно удалить?" : "Удалить"}
            </Action>
          </div>
        ))}
      </Card>
    </>
  );
}

/** Забаненные кандидаты (правило владельца 06.12.2026): служба их не
 *  опрашивает, в отобранных их нет и при новых фильтрах; снять бан — здесь. */
function Banned({ list, onReply }: { list: { wallet: string; at: number }[]; onReply: (r: AutotradeReply) => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!list.length) return null;
  const unban = (w: string) => {
    setBusy(true);
    void autotradeKeptBan(w, false).then((r) => {
      setBusy(false);
      if (!r?.ok) {
        toast((r as { error?: string } | null)?.error === "no_write" ? "Сервер не может сохранить" : "Нет связи с сервером", "err");
        return;
      }
      onReply(r);
      toast("Бан снят — проходит фильтр, значит снова в отобранных");
    });
  };
  return (
    <>
      <SectionTitle>В бане — не опрашиваем и не показываем</SectionTitle>
      <Card pad={false}>
        <Row title={`Забанено: ${list.length}`} wrap onClick={() => setOpen((o) => !o)}
             sub={`при смене фильтров они не появятся снова${open ? " · скрыть" : " · нажмите — список"}`} />
        {open ? list.map((b) => (
          <Row key={b.wallet} title={wal(b.wallet)} sub={`в бане с ${when(b.at)}`}
               action={<Action kind="ghost" disabled={busy} onClick={() => unban(b.wallet)}>Снять бан</Action>} />
        )) : null}
      </Card>
    </>
  );
}

/** Вкладка: «Старт»/«Стоп», счета друзей, сохранённые, реальная торговля, бан. */
export function AutotradeScreen() {
  const { st, set: setSt, failed, lost, retry } = useAutotrade();
  // Сохранить трейдера из отобранных: с этой минуты бот входит по его сигналам.
  const save = (w: string) => {
    void autotradeKeptAdd(w).then((r) => {
      if (!r?.ok) {
        toast((r as { error?: string } | null)?.error === "no_write" ? "Сервер не может сохранить" : "Нет связи с сервером", "err");
        return;
      }
      setSt(r);
      toast("Трейдер сохранён — бот входит по его сигналам");
    });
  };
  // Бан кандидата: служба его больше не опрашивает, в отобранных его нет и при новых фильтрах.
  const ban = (w: string) => {
    void autotradeKeptBan(w, true).then((r) => {
      if (!r?.ok) {
        toast((r as { error?: string } | null)?.error === "no_write" ? "Сервер не может сохранить" : "Нет связи с сервером", "err");
        return;
      }
      setSt(r);
      toast("Трейдер в бане — больше его не покажем; открытую копию, если есть, бот доведёт до конца");
    });
  };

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

  if (failed) return <Frame title="Автоторговля"><LoadFailed retry={retry} /></Frame>;
  if (!st) return <Frame title="Автоторговля"><Skeleton rows={6} /></Frame>;

  return (
    <Frame title="Автоторговля" sub="Копирование трейдеров Hyperliquid · фьючерсы OKX">
      <LostRow at={lost} />
      <Card>
        <Row title="Модуль" value={st.on ? "Включён" : "Остановлен"} tone={st.on ? "up" : "dn"}
             sub={st.on ? "Бот входит в сделки по сигналам сохранённых трейдеров"
               : "Новых сделок нет; открытые позиции бот ведёт до выхода"} wrap />
        <div className="at-switch">
          <Action kind="primary" disabled={busy || st.on} onClick={() => flip(true)}>Старт</Action>
          <Action kind="danger" disabled={busy || !st.on} onClick={() => flip(false)}>Стоп</Action>
        </div>
        {st.live ? null : (
          <Row title="Реальная торговля не установлена" wrap
               sub="На сервере: sudo bash /home/vadymdota2/WhaleScanner/tools/autotrade-install.sh, затем ключ OKX в /etc/whale-autotrade.env" />
        )}
      </Card>

      {st.bitget ? <BitgetCard b={st.bitget} onReply={setSt} /> : null}

      {st.live ? <Friends list={st.accounts ?? []} onReply={setSt} /> : null}

      {st.live ? <Kept list={st.kept ?? []} onReply={setSt} /> : null}

      {st.live ? <Live l={st.live} on={st.on} saved={new Set((st.kept ?? []).map((k) => k.wallet))}
                          banned={new Set((st.banned ?? []).map((b) => b.wallet))} onSave={save} onBan={ban} /> : null}

      {st.live ? <Banned list={st.banned ?? []} onReply={setSt} /> : null}

    </Frame>
  );
}
