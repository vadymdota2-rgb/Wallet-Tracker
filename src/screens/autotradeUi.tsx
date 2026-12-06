/**
 * Общее для закрытых вкладок владельца «Автоторговля» и «Бэктест»:
 * частота обновления, короткий кошелёк, время, цена, PF и список трейдеров.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Action, Card, Empty, Row, SectionTitle } from "../components/ui";
import { fetchAutotrade } from "../lib/api";
import { LIQ_NEAR_PCT, liqGap } from "../lib/autotrade";
import { pct, usd } from "../lib/format";
import type { AtLeader, AtLiveOpen, AutotradeReply } from "../lib/types";

/** Как часто вкладка берёт свежее состояние с сервера, пока открыта. */
export const REFRESH_MS = 30_000;

/** Кошелёк коротко: «0x1234567890…». */
export const wal = (w: string): string => (w.length > 12 ? `${w.slice(0, 10)}…` : w || "—");

/** Трейдеры для копирования: кошелёк, их сделки за 30 дней и итог; detail —
 *  разворот трейдера по нажатию (всё о нём), нет — строки не нажимаются. */
export function Leaders({ title, rows, detail, empty, onSave, onBan }: {
  title: string; rows: AtLeader[]; detail?: (wallet: string) => ReactNode;
  /** Текст, когда строк нет (по умолчанию — «трейдеров нет, бот не входит»). */
  empty?: string;
  /** «В сохранённые» — у кандидатов во вкладке «Автоторговля» (сохранённые — своим списком, 06.12.2026). */
  onSave?: (wallet: string) => void;
  /** «В бан» у кандидата (правило владельца 06.12.2026): второе нажатие — бан. */
  onBan?: (wallet: string) => void;
}) {
  const [open, setOpen] = useState("");
  const [arm, setArm] = useState("");
  useEffect(() => {
    if (!arm) return;
    const id = setTimeout(() => setArm(""), 5000);
    return () => clearTimeout(id);
  }, [arm]);
  // Первое нажатие «В бан» — только «взвести» (window.confirm в части клиентов Telegram нет).
  const ban = (w: string) => {
    if (arm !== w) {
      setArm(w);
      return;
    }
    setArm("");
    onBan?.(w);
  };
  const shown = detail ? rows : rows.slice(0, 15);
  return (
    <>
      <SectionTitle>{title}</SectionTitle>
      <Card pad={false}>
        {rows.length ? shown.map((w) => (
          <div key={w.wallet} className={onSave || onBan ? "at-cand" : undefined}>
            <Row title={wal(w.wallet)} sub={`${w.trades} сделок за 30 дней · в плюс ${w.wins} (${pct(100 * w.wins / Math.max(1, w.trades), 0, false)})`
              + ` · самая долгая позиция ${w.hold_h} ч`
              + `${detail ? (open === w.wallet ? " · скрыть" : " · нажмите — всё о нём") : ""}`}
                 value={usd(w.pnl, true)} tone={w.pnl >= 0 ? "up" : "dn"}
                 {...(detail ? { onClick: () => setOpen((o) => (o === w.wallet ? "" : w.wallet)) } : {})} />
            {onSave || onBan ? (
              <div className="at-acts">
                {onSave ? <Action kind="ghost" onClick={() => onSave(w.wallet)}>В сохранённые</Action> : null}
                {onBan ? (
                  <Action kind={arm === w.wallet ? "danger" : "ghost"} onClick={() => ban(w.wallet)}>
                    {arm === w.wallet ? "Точно в бан?" : "В бан"}
                  </Action>
                ) : null}
              </div>
            ) : null}
            {detail && open === w.wallet ? detail(w.wallet) : null}
          </div>
        )) : empty ? <Row title={empty} wrap /> : <Row title="Трейдеров нет" wrap sub="ни у кого за 30 дней нет 5–200 сделок с винрейтом от 95 %, ROI от 10 % и позициями, закрытыми полностью в течение 14 дней (и без «залётных»: стаж от 14 дней, полностью закрыли от 3 позиций (заходы, а не части закрытий) минимум в 2 разных днях, без ликвидаций, плюсы не меньше 2 × минусов, счёт в убытке пополняли не больше 2 раз), — бот не входит" />}
      </Card>
    </>
  );
}

export const when = (ms: number) =>
  ms > 0 ? new Date(ms).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";

export const pf = (v: number | null) => (v === null ? "∞" : v.toFixed(2));

export const price = (v: number) => (v >= 1000 ? v.toLocaleString("ru-RU", { maximumFractionDigits: 2 })
  : v.toPrecision(5).replace(/\.?0+$/, ""));

/** Где ликвидация позиции: цена и запас от нынешней цены; близко — с
 *  предупреждением; OKX не дал оценку — так и пишем. */
export function liqText(op: AtLiveOpen): string {
  const gap = liqGap(op);
  if (op.liq === undefined || gap === null) return "ликвидация: OKX не даёт оценку";
  return `${gap < LIQ_NEAR_PCT ? "⚠ " : ""}ликвидация ${price(op.liq)} — до неё ${gap.toFixed(1)}%`;
}

/** «1 сделка», «3 сделки», «5 сделок». */
export const deals = (n: number) => {
  const d = n % 10, h = n % 100;
  return `${n} ${d === 1 && h !== 11 ? "сделка" : d >= 2 && d <= 4 && (h < 12 || h > 14) ? "сделки" : "сделок"}`;
};

/** Состояние вкладки владельца с сервера и его обновление.
 *
 *  Раз в REFRESH_MS — свежее, но только пока вкладка на экране: свёрнутое
 *  приложение (Telegram в фоне) запросов не шлёт — телефон всё равно обрывает
 *  им сеть; развернули — сразу свежее. Сбой обновления, когда данные уже
 *  есть, не стирает экран: прежние данные остаются, `lost` — когда сервер не
 *  ответил (следующий удачный ответ его снимает). `failed` — только если
 *  данных не было ни разу (тогда — «Повторить»). */
export function useAutotrade() {
  const [st, setSt] = useState<AutotradeReply | null>(null);
  const [failed, setFailed] = useState(false);
  const [lost, setLost] = useState(0);
  const [tick, setTick] = useState(0);
  const have = useRef(false);

  useEffect(() => {
    let alive = true;
    void fetchAutotrade().then((r) => {
      if (!alive) return;
      if (r?.ok) {
        have.current = true;
        setSt(r);
        setFailed(false);
        setLost(0);
      } else if (have.current) setLost(Date.now());
      else setFailed(true);
    });
    return () => {
      alive = false;
    };
  }, [tick]);

  useEffect(() => {
    const refresh = () => setTick((n) => n + 1);
    const id = setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
    const back = () => { if (!document.hidden) refresh(); };
    document.addEventListener("visibilitychange", back);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);

  const set = (r: AutotradeReply) => {
    have.current = true;
    setSt(r);
    setLost(0);
  };
  const retry = () => {
    setFailed(false);
    setTick((n) => n + 1);
  };
  return { st, set, failed, lost, retry, refresh: () => setTick((n) => n + 1) };
}

/** Первая загрузка не удалась: причина и «Повторить» (а не тупик). */
export function LoadFailed({ retry }: { retry: () => void }) {
  return (
    <>
      <Empty text="Нет доступа или нет связи с сервером" hint="Проверьте интернет и нажмите «Повторить»" />
      <Action kind="ghost" onClick={retry}>Повторить</Action>
    </>
  );
}

/** Сервер не ответил на обновление: данные на экране — прежние. */
export function LostRow({ at }: { at: number }) {
  return at ? (
    <Row title="Нет связи с сервером" tone="dn" wrap
         sub={`на экране — данные до ${when(at)}; обновится само, как только сервер ответит`} />
  ) : null;
}
