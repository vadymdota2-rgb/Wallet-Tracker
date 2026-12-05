/**
 * Общее для закрытых вкладок владельца «Автоторговля» и «Бэктест»:
 * частота обновления, короткий кошелёк, время, цена, PF и список трейдеров.
 */
import { Card, Row, SectionTitle } from "../components/ui";
import { pct, usd } from "../lib/format";
import type { AtLeader } from "../lib/types";

/** Как часто вкладка берёт свежее состояние с сервера, пока открыта. */
export const REFRESH_MS = 30_000;

/** Кошелёк коротко: «0x1234567890…». */
export const wal = (w: string): string => (w.length > 12 ? `${w.slice(0, 10)}…` : w || "—");

/** Трейдеры для копирования: кошелёк, их сделки за 30 дней и итог. */
export function Leaders({ title, rows }: { title: string; rows: AtLeader[] }) {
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

export const when = (ms: number) =>
  ms > 0 ? new Date(ms).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";

export const pf = (v: number | null) => (v === null ? "∞" : v.toFixed(2));

export const price = (v: number) => (v >= 1000 ? v.toLocaleString("ru-RU", { maximumFractionDigits: 2 })
  : v.toPrecision(5).replace(/\.?0+$/, ""));

/** «1 сделка», «3 сделки», «5 сделок». */
export const deals = (n: number) => {
  const d = n % 10, h = n % 100;
  return `${n} ${d === 1 && h !== 11 ? "сделка" : d >= 2 && d <= 4 && (h < 12 || h > 14) ? "сделки" : "сделок"}`;
};
