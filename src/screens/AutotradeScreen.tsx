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
import { autotradeRun, autotradeStart, autotradeStop, fetchAutotrade } from "../lib/api";
import { shortInst, skipsLine } from "../lib/autotrade";
import { pct, usd } from "../lib/format";
import { toast } from "../components/Toast";
import type { AtAccuracy, AtCalibration, AtCheck, AtGroup, AtLeader, AtLive, AtStats, AtSummary, AutotradeReply } from "../lib/types";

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
        )) : <Row title="Трейдеров нет" wrap sub="ни у кого за 30 дней нет 5–200 сделок с винрейтом от 99 % и позициями, закрытыми полностью в течение 7 дней (и без «залётных»: стаж от 14 дней, 2 разных дня, без ликвидаций), — бот не входит" />}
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

const pctOr = (v: number | null) => (v === null ? "—" : `${v} %`);

/** Точность бэктеста: решения, сделки и итог — как у живого бота; в
 *  значении — худшая из трёх (честно), «—» — сравнивать пока не с чем. */
function Accuracy({ a }: { a: AtAccuracy }) {
  const known = [a.decisions_pct, a.trades_pct, a.pnl_pct].filter((x): x is number => x !== null);
  const worst = known.length ? Math.min(...known) : null;
  return (
    <Row title="Точность бэктеста" value={pctOr(worst)} wrap
         {...(worst !== null ? { tone: worst >= 95 ? "up" as const : "dn" as const } : {})}
         sub={`решения ${pctOr(a.decisions_pct)} (сигналов ${a.decisions}: вошли или нет — так же, как бот); `
           + `сделки ${pctOr(a.trades_pct)} (сделок бота есть и в бэктесте); `
           + `итог ${pctOr(a.pnl_pct)} (бот ${pct(a.pnl_live_pct, 2)}, бэктест ${pct(a.pnl_model_pct, 2)} от номинала); `
           + `цена входа отличается в среднем на ${a.entry_abs_pct}%, выхода — на ${a.exit_abs_pct}%`} />
  );
}

/** Затраты и задержка бэктеста — откуда взяты (живой бот — его счёт OKX и журналы). */
function calibrationLine(c: AtCalibration): string {
  const from = (k: string) => c.source[k] ?? "оценка";
  return `комиссии ${c.fee_taker_pct}% / ${c.fee_maker_pct}% — ${from("fee_taker")}; `
    + `задержка ведения копии ${c.delay_s} с — ${from("delay")}${c.samples.delay ? ` (${c.samples.delay} выходов)` : ""}; `
    + `проскальзывание входа ${c.slippage_pct}% — ${from("slippage")}${c.samples.slippage ? ` (${c.samples.slippage} сделок)` : ""}`
    + (c.live_sizes ? `; маржа и плечо как у бота — ${c.live_sizes} входов` : "");
}

/** Сверка бэктеста с настоящими сделками бота за тот же период: близко к
 *  нулю — бэктесту можно верить; разницы — в % (размер у бэктеста свой). */
function Check({ c }: { c: AtCheck }) {
  const tone = (v: number) => (v >= 0 ? "up" as const : "dn" as const);
  return (
    <>
      <SectionTitle>Бэктест: сверка с реальной торговлей</SectionTitle>
      <Card pad={false}>
        {c.accuracy ? <Accuracy a={c.accuracy} /> : null}
        {!c.live ? (
          <Row title="Сделок бота за период нет" wrap
               sub="Сверка появится после первых закрытых сделок бота: те же сделки в бэктесте — по цене, времени и итогу" />
        ) : (
          <>
            <Row title="Совпали" value={`${c.matched} из ${c.live}`} tone={c.matched >= c.live * 0.8 ? "up" : "dn"} wrap
                 sub={`тот же сигнал трейдера (у прежних записей — та же бумага, сторона и трейдер, вход рядом); только у бота — ${c.live_only}, `
                   + `только у бэктеста — ${c.model_only} (с ${when(c.from)}; бот мог быть выключен «Стопом»)`} />
            {c.matched ? (
              <>
                <Row title="Вход бэктеста" value={`${c.entry_delay_min >= 0 ? "+" : ""}${c.entry_delay_min.toFixed(1)} мин`} wrap
                     sub={`цена ${pct(c.entry_diff_pct, 3)} к цене бота (плюс — бэктест вошёл лучше); выход ${pct(c.exit_diff_pct, 3)}`} />
                <Row title="Итог сделки" value={`${c.pct_diff >= 0 ? "+" : ""}${c.pct_diff.toFixed(3)} п. п.`}
                     tone={Math.abs(c.pct_diff) <= 0.1 ? "up" : "dn"} wrap
                     sub={`бэктест минус бот, от номинала: близко к нулю — бэктесту можно верить; выход тот же — ${c.same_exit} из ${c.matched}`} />
              </>
            ) : null}
            {[...c.rows].reverse().slice(0, 10).map((r, i) => (
              <Row key={i} wrap title={`${r.coin} · ${r.side > 0 ? "лонг" : "шорт"} · ${when(r.live_in)}`}
                   sub={`бот: ${price(r.live_px_in)} → ${price(r.live_px_out)} ${pct(r.live_pct, 2)} · `
                     + (r.model_in !== undefined && r.model_px_in !== undefined && r.model_px_out !== undefined
                       ? `бэктест: ${price(r.model_px_in)} → ${price(r.model_px_out)} ${pct(r.model_pct, 2)}`
                       : "бэктест не вошёл")}
                   value={r.model_pct !== undefined ? `${(r.model_pct - r.live_pct >= 0 ? "+" : "")}${(r.model_pct - r.live_pct).toFixed(2)} п. п.` : "—"}
                   {...(r.model_pct !== undefined ? { tone: tone(r.model_pct - r.live_pct) } : {})} />
            ))}
          </>
        )}
      </Card>
    </>
  );
}

const VENUE: Record<string, string> = {
  eea: "как у счёта: европейский OKX, бессрочные XPERP", global: "как у счёта: глобальный OKX, USDT-SWAP", all: "все USDT-SWAP OKX",
};

/** Реальная торговля на OKX: счёт, позиция бота, статистика, сделки. */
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
               sub={`винрейт от 99 %, 5–200 сделок за 30 дней, торгуют от 14 дней в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов, каждая позиция закрыта полностью в течение 7 дней — из ${l.leaders.wallets} трейдеров с закрытиями; список — раз в сутки`} />
        ) : null}
        {l.scan ? (
          <Row title="Опрос отобранных" value={`${l.scan.wallets} мин круг`} wrap {...(l.scan.ok ? {} : { tone: "dn" as const })}
               sub={`прямо с Hyperliquid по кругу, один трейдер в минуту (основная площадка и xyz) — единственный источник входов: последний — ${wal(l.scan.wallet)} ${when(l.scan.at)}`
                 + (l.scan.ok ? "" : " — Hyperliquid не ответил, дальше по кругу")} />
        ) : null}
        {l.error ? <Row title="Ошибка" sub={l.error} tone="dn" wrap /> : null}
        {l.key_problem ? (
          <Row title="OKX не принимает ордера бота" tone="dn" wrap
               sub={`${l.key_problem}. Сигналы есть — дело в правах ключа; бумаги не исключаются, бот проверяет снова раз в 30 минут.`} />
        ) : null}
        <Row title="Капитал счёта" value={l.equity != null ? usd(l.equity) : "—"}
             sub={"копирование трейдеров: винрейт от 99 % (5–200 сделок за 30 дней; не «залётные» — торгуют от 14 дней в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов), каждую позицию закрывают полностью в течение 7 дней; список — раз в сутки; "
               + "сигналы — только с Hyperliquid: отобранные опрашиваются по кругу, один в минуту (база бота — только для отбора трейдеров и бэктеста); три стойла по трети капитала, по одной позиции на бумагу: трейдер открыл позицию — бот занимает свободное стойло и входит в ту же сторону рыночным ордером, когда цена не хуже 0,2 % от его цены входа (цена хуже — ждём до 2 часов за всеми трейдерами сразу); для сигнала стойло — как весь депозит: маржа — как у него: изолированная — та же доля стойла, какую он вложил в позицию от своего капитала, плечо — его (выше 10× — 10×), поэтому и ликвидация — как у него; кросс — и у нас кросс, а весь его капитал — наше стойло (позиция — стойло × его позиция / его капитал, не больше 10 стойл; ликвидацию держит весь счёт); сделка закрылась — стойло свободно, бот берёт следующий сигнал; держим, сколько держит он (выхода по времени нет); "
               + "дальше — как он: долил — доливаем в его пропорции, пока маржа позиции меньше 95 % её стойла (дальше не усредняем), закрыл часть — закрываем ту же долю; доливы и частичные закрытия — лимитным ордером по своей стороне стакана (комиссия мейкера меньше), не исполнился за 20 секунд — переставляем по новой цене, пока не исполнится; закрыл 90 % позиции и больше — закрываем всё; зеркало по времени: его позиция — раз в 30 секунд с Hyperliquid, его тейки и стопы повторяем сразу, как сработали; своего тейка и стопа нет"} />
      </Card>

      <SectionTitle>{`Позиции бота: ${opens.length}`}</SectionTitle>
      <Card pad={false}>
        {opens.map((op) => [
          <Row key={op.inst} wrap title={`${op.slot !== undefined ? `Стойло ${op.slot + 1} · ` : ""}${shortInst(op.inst)} · ${op.side > 0 ? "лонг" : "шорт"}`}
               sub={`вход ${when(op.opened)} по ${price(op.px)} · сейчас ${op.mark ? price(op.mark) : "—"}`
                 + ` · трейдер ${wal(op.wallet ?? "")} · ${usd(op.notional)}${op.lev ? ` · плечо ${op.lev}×` : ""}`
                 + `${op.margin_pct ? ` · маржа ${op.margin_pct}% капитала${op.td === "isolated" ? " (изолированная)" : op.td === "cross" ? " (кросс: его капитал — стойло)" : ""}` : ""}`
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
        {opens.length || l.pending ? null : <Row title="Позиций бота нет" sub="Ждём: отобранный трейдер откроет позицию — бот входит с ним в свободное стойло (треть капитала): маржа — как у него (изолированная — его доля капитала от стойла, плечо — его до 10×; кросс — его капитал — наше стойло)" wrap />}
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
        <Row title="Итог" value={usd(s.net, true)} tone={s.net >= 0 ? "up" : "dn"}
             sub={`${s.trades} сделок · ${s.per_day} в день`} valueSub={`комиссии ${usd(s.fees, true)} · фандинг ${usd(s.funding, true)}`} />
        <Row title="Винрейт" value={pct(s.win_pct, 1, false)} tone={s.win_pct >= 50 ? "up" : "dn"}
             sub={`прибыль ${usd(s.avg_win, true)} · убыток ${usd(s.avg_loss, true)}`} />
        <Row title="Profit factor" value={pf(s.pf)} />
        <Row title="Макс. просадка" value={usd(-s.max_dd)} tone="dn" sub="по закрытым сделкам" />
      </Card>
      {l.equity_curve.length > 1 ? (
        <Card><TrendChart values={l.equity_curve.map((p) => p[1])} /></Card>
      ) : null}

      {l.trades.length ? (
        <>
          <SectionTitle>Сделки бота</SectionTitle>
          <Card pad={false}>
            {[...l.trades].reverse().slice(0, 30).map((t, i) => (
              <Row key={i} wrap title={`${shortInst(t.inst)} · ${t.side > 0 ? "лонг" : "шорт"}`}
                   sub={`${when(t.opened)} по ${price(t.px_in)} → ${when(t.closed)}${t.px_out ? ` по ${price(t.px_out)}` : ""} · ${t.why}`}
                   value={usd(t.pnl, true)} tone={t.pnl >= 0 ? "up" : "dn"} />
            ))}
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

  // Пока сервер считает — заглядывать раз в минуту.
  useEffect(() => {
    if (!st?.running) return;
    const id = setInterval(() => setTick((n) => n + 1), 60_000);
    return () => clearInterval(id);
  }, [st?.running]);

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

      {st.live ? <Live l={st.live} on={st.on} /> : null}

      {!b ? (
        <Empty text="Итога бэктеста ещё нет"
               hint="«Пересчитать сейчас» — и при «Стопе»: торговля не включается; обычно 5–30 минут." />
      ) : (
        <>
          <Overview s={b} />
          {b.check ? <Check c={b.check} /> : null}
          <Exits s={b} />
          <Active s={b} />
          <Card>
            <Row title={b.verdict ? "Правила окупаются" : "Правила пока не окупаются"} wrap tone={b.verdict ? "up" : "dn"}
                 sub={`Повтор последних ${Math.round((b.period.to - b.period.from) / 86_400_000)} дн. по правилам `
                   + `живого бота; ${b.verdict ? "критерий на последней четверти пройден" : "критерий на последней четверти не пройден"}.`} />
            <Row title="Критерий" wrap
                 sub={`на последней четверти: итог > 0, PF ≥ ${b.criteria.pf_ge}, сделок ≥ ${b.criteria.trades_ge}, просадка ≤ ${usd(b.criteria.max_dd_le)}`} />
            <Row title="Правила" wrap
                 sub={"копирование трейдеров: на каждые сутки — отобранные по их сделкам за 30 дней ДО этих суток (без взгляда в будущее): винрейт от 99 % (5–200 сделок; торгуют от 14 дней в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов), позиции закрыты полностью в течение 7 дней; "
                   + "три стойла по трети капитала, по одной позиции на бумагу; его новую позицию бот видит на своём опросе по кругу (один трейдер в минуту; открыл и закрыл между визитами — не видит) — вход с той свечи, где цена не хуже 0,2 % от его входа (вход по рынку, с проскальзыванием) (ждём до 2 часов за всеми трейдерами сразу), маржа — как у него: кросс — его капитал — наше стойло (ликвидацию держит весь счёт), изолированная — его доля капитала от стойла, плечо — его, не выше 10×, ликвидация — по марже позиции (режима маржи в базе нет — как задано в итоге; входы бота — как у него); его доливки — в его пропорции, пока маржа позиции меньше 95 % её стойла, закрытия — в той же доле (доливы и частичные закрытия — лимитом мейкера, без проскальзывания) (закрыл 90 % и больше — закрываем всё) — когда бот видит его сделку (задержка ведения копии), по цене внутри минуты; его выход не попал в базу — выходим на его следующей сделке; он ликвидирован — выходим; держим, сколько держит он; "
                   + "своего тейка и стопа нет"} />
            {b.leaders.days.length ? (
              <Row title="Трейдеров в сутки" wrap
                   value={`${Math.min(...b.leaders.days.map((d) => d[1]))}–${Math.max(...b.leaders.days.map((d) => d[1]))}`}
                   sub="сколько кошельков проходили отбор в разные сутки периода" />
            ) : null}
            <Row title="Сигналы в повторе" wrap sub={skipsLine(b.skips)} />
            <Row title="Данные" wrap
                 sub={`${b.data.signals} сигналов; минутные свечи OKX — запросов ${b.data.requests}${b.data.errors ? `, сбоев ${b.data.errors}` : ""}; `
                   + `бумаги — ${VENUE[b.venue.name] ?? b.venue.name} (${b.venue.coins}${b.venue.blocked ? `, исключено OKX — ${b.venue.blocked}` : ""}); `
                   + `плечо — его, до ${b.sizing.leverage}×, маржа трейдеров без данных — ${b.sizing.margin_mode === "cross" ? "кросс (его капитал — стойло)" : "изолированная"}, ${b.sizing.max_open} стойла по ${b.sizing.slot_pct}% капитала, доливы — пока маржа позиции меньше ${b.sizing.max_margin_pct}% стойла; `
                   + "ликвидация — по маркировочной цене; "
                   + `комиссия ${b.sizing.fee_taker_pct}% за сторону (лимиты — ${b.sizing.fee_maker_pct}%), проскальзывание ${b.sizing.slippage_pct}%`
                   + `${b.sizing.impact_pct ? ` + до ${b.sizing.impact_pct}% по размеру к обороту минуты` : ""}; `
                   + `фандинг ${usd(-b.funding, true)} (уже в итогах)`} />
            {b.calibration ? <Row title="Затраты и задержка" wrap sub={calibrationLine(b.calibration)} /> : null}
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
          <Leaders title="Трейдеры на последние сутки повтора" rows={b.leaders.last} />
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
