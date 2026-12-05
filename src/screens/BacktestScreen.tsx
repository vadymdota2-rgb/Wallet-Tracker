/**
 * «Бэктест» — закрытая вкладка владельца: сделки отобранных трейдеров из
 * базы, наложенные на нашу модель (WhaleScanner/tools/autotrade_replay.py),
 * ход пересчёта и кнопка «Пересчитать сейчас». Реальная торговля, друзья и
 * сохранённые трейдеры — во вкладке «Автоторговля».
 *
 * Данные — тот же ответ, что у «Автоторговли» (/api/owner/autotrade: только
 * владельцу, остальным 404), из него вкладка берёт только бэктест.
 */
import { useEffect, useState } from "react";
import { Frame } from "./Screen";
import { Action, Card, Empty, Row, SectionTitle, Skeleton } from "../components/ui";
import { TrendChart } from "../components/Chart";
import { autotradeRun, fetchAutotrade } from "../lib/api";
import { skipsLine } from "../lib/autotrade";
import { pct, usd } from "../lib/format";
import { toast } from "../components/Toast";
import type { AtGroup, AtStats, AtSummary, AutotradeReply } from "../lib/types";
import { Leaders, REFRESH_MS, deals, pf, price, wal, when } from "./autotradeUi";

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


const EXIT_ORDER = ["трейдер вышел", "трейдер ликвидирован", "стоп-кран", "ликвидация", "открыта"];
const EXIT_LABEL: Record<string, string> = {
  "трейдер вышел": "Вслед за трейдером", "трейдер ликвидирован": "Трейдер ликвидирован",
  "стоп-кран": "Стоп-кран (зеркало сломано)", "ликвидация": "Наша ликвидация", "открыта": "Открыта на конец данных",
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
export function BacktestScreen() {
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

  // Пока вкладка открыта — свежий ход пересчёта раз в 30 секунд.
  useEffect(() => {
    const id = setInterval(() => setTick((n) => n + 1), REFRESH_MS);
    return () => clearInterval(id);
  }, []);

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

  if (failed) return <Frame title="Бэктест"><Empty text="Нет доступа или нет связи с сервером" /></Frame>;
  if (!st) return <Frame title="Бэктест"><Skeleton rows={6} /></Frame>;

  const b = st.backtest;
  return (
    <Frame title="Бэктест" sub="Сделки трейдеров бота за 30 дней на нашей модели">
      <Card>
        <Row title="Пересчёт" sub={st.running ? `идёт с ${when(st.started * 1000)}${st.progress ? ` · ${st.progress}` : ""}`
               : `следующий ${when(st.next * 1000)} (ночью, пока модуль включён)`}
             value={b ? when(b.generated_at * 1000) : "ещё не было"} valueSub="последний" wrap />
        {st.error ? <Row title="Сбой прошлого пересчёта" sub={st.error} tone="dn" wrap /> : null}
        <Action kind="ghost" disabled={st.running} onClick={run}>
          {st.running ? "Считается…" : "Пересчитать сейчас"}
        </Action>
      </Card>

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
