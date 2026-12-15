/**
 * Общее для закрытой вкладки владельца «Автоторговля»: частота обновления,
 * короткий кошелёк, время, цена, PF и список кандидатов.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Action, Card, Empty, Row, SectionTitle } from "../components/ui";
import { fetchAutotrade } from "../lib/api";
import { LIQ_NEAR_PCT, RULES_TEXT, liqGap } from "../lib/autotrade";
import { pct, usd } from "../lib/format";
import type { AtLeader, AtLiveOpen, AtTraderCard, AutotradeReply } from "../lib/types";

/** Как часто вкладка берёт свежее состояние с сервера, пока открыта. */
export const REFRESH_MS = 30_000;

/** Кошелёк коротко: «0x1234567890…». */
export const wal = (w: string): string => (w.length > 12 ? `${w.slice(0, 10)}…` : w || "—");

/** Строка кандидата: позиции за полгода, умение, ход в его пользу, ROI, худшая позиция, «похож на». */
function leaderSub(w: AtLeader): string {
  return [w.entries !== undefined ? `${w.entries} позиций за 180 дней` : null,
          w.dsr !== undefined ? `умение ${pct(w.dsr, 0, false)}` : null,
          w.edge !== undefined ? `ход в его пользу ${pct(w.edge, 2)} за позицию` : null,
          w.roi !== undefined ? `ROI ${pct(w.roi, 1)}` : null,
          w.worst !== undefined ? `худшая позиция −${pct(w.worst, 1, false)} капитала` : null,
          `в плюс ${w.wins} из ${w.trades} закрытий (${pct(100 * w.wins / Math.max(1, w.trades), 0, false)})`,
          `самая долгая позиция ${w.hold_h} ч`,
          w.twin ? `похож на ${wal(w.twin)} — вместе один трейдер с двойным риском` : null,
          w.near ? `сверка с Hyperliquid пройдена — найден среди пограничных: в базе бота данных мало, не прошёл «${w.near}»`
            : w.hl === "ok" ? "сверка с Hyperliquid пройдена: все правила по всем его сделкам — цифры оттуда"
            : w.hl === "wait" ? "сверка с Hyperliquid идёт — пока цифры базы бота, сохранить — после сверки" : null].filter(Boolean).join(" · ");
}

/** Карточка отбора сохранённого (по его сделкам с Hyperliquid за 180 дней) одной строкой: позиции,
 *  умение, ход, ROI, худшая позиция, коротких, итог — прошёл бы отбор или какие правила нет. */
export function keptCardText(c: AtTraderCard | undefined): string {
  if (!c) return "сверка с Hyperliquid ещё не сделана — служба сверяет сама, один раз: обычно через несколько минут после сохранения";
  return [`отбор по Hyperliquid ${cardWindow(c)}: ${c.entries ?? 0} позиций`,
          `умение ${c.dsr !== undefined ? pct(c.dsr, 0, false) : "не посчитано"}`,
          c.edge !== undefined ? `ход в его пользу ${pct(c.edge, 2)} за позицию` : null,
          `ROI ${c.roi !== undefined ? pct(c.roi, 1) : "— (капитала нет)"}`,
          c.worst !== undefined ? `худшая позиция −${pct(c.worst, 1, false)} капитала` : null,
          c.short !== undefined ? `коротких (до 20 минут) ${pct(c.short, 0, false)}` : null,
          cardVerdict(c)].filter(Boolean).join(" · ");
}

/** Сверка сохранённого с Hyperliquid пройдена: карточка по его сделкам (есть сутки сверки),
 *  ни одного непройденного правила и всё проверено — у такого в списке галочка ✓. */
export function keptPassed(c: AtTraderCard | undefined): boolean {
  return c?.day !== undefined && c.fails?.length === 0 && !c.unsure?.length;
}

/** Когда была сверка сохранённого и прошёл ли: сверка — один раз (правило владельца 14.12.2026: «этого
 *  достаточно, чтобы понять, нужен он или нет»). Сверки не было — пусто. */
export function keptCheckText(c: AtTraderCard | undefined): string {
  if (c?.day === undefined) return "";
  const d = new Date(c.day).toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
  return `${keptPassed(c) ? "✓ сверка с Hyperliquid пройдена" : "сверка с Hyperliquid не пройдена"} ${d}`;
}

/** Окно карточки: все 180 дней или «за N дней из 180 (с даты)» — Hyperliquid хранит последние 10 000 сделок. */
export function cardWindow(c: AtTraderCard): string {
  if (!c.capped || c.from === undefined || c.day === undefined) return "за 180 дней";
  const days = Math.max(0, Math.floor((c.day - c.from) / 86_400_000));
  return `за ${days} ${days % 10 === 1 && days % 100 !== 11 ? "день" : days % 10 >= 2 && days % 10 <= 4 && (days % 100 < 10 || days % 100 >= 20) ? "дня" : "дней"} из 180 `
    + `(Hyperliquid хранит последние 10 000 сделок — сделки с ${new Date(c.from).toLocaleDateString("ru-RU", { day: "numeric", month: "short" })})`;
}

/** Итог по правилам: «прошёл бы отбор» / «не прошёл бы: …»; чего по карточке не проверить — отдельно. */
export function cardVerdict(c: AtTraderCard): string {
  const unsure = c.unsure?.length ? `не проверить по этим данным: ${c.unsure.join("; ")}` : "";
  const fails = c.fails?.length ? `не прошёл бы: ${c.fails.join("; ")}` : unsure ? "остальные правила прошёл бы" : "прошёл бы отбор";
  return [fails, unsure].filter(Boolean).join(" · ");
}

/** Трейдеры для копирования: кошелёк, их позиции за полгода и итог; detail —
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
  const shown = detail ? rows : rows.slice(0, 15);
  return (
    <>
      <SectionTitle>{title}</SectionTitle>
      <Card pad={false}>
        {rows.length ? shown.map((w) => (
          <div key={w.wallet} className={onSave || onBan ? "at-cand" : undefined}>
            <Row title={wal(w.wallet)} sub={leaderSub(w) + `${detail ? (open === w.wallet ? " · скрыть" : " · нажмите — всё о нём") : ""}`}
                 value={usd(w.pnl, true)} tone={w.pnl >= 0 ? "up" : "dn"}
                 {...(detail ? { onClick: () => setOpen((o) => (o === w.wallet ? "" : w.wallet)) } : {})} />
            {/* Сверка с Hyperliquid — главная перед сохранением (правило владельца 13.12.2026): идёт — сохранить нельзя. */}
            <CandActs wallet={w.wallet} wait={w.hl === "wait"} {...(onSave ? { onSave } : {})} {...(onBan ? { onBan } : {})} />
            {detail && open === w.wallet ? detail(w.wallet) : null}
          </div>
        )) : empty ? <Row title={empty} wrap /> : <Row title="Трейдеров нет" wrap sub={`никто не прошёл отбор (${RULES_TEXT})`} />}
      </Card>
    </>
  );
}

/** Кнопки трейдера из отбора: «В сохранённые» и «В бан» — у кандидатов и у не прошедших сверку с
 *  Hyperliquid (правило владельца 15.12.2026: «этих я тоже хочу добавлять или банить»). wait — сверка
 *  идёт, сохранить нельзя. Первое нажатие «В бан» — только «взвести» на 5 с (window.confirm в части
 *  клиентов Telegram нет). Ни одной кнопки — ничего. */
export function CandActs({ wallet, wait = false, onSave, onBan }: {
  wallet: string; wait?: boolean; onSave?: (wallet: string) => void; onBan?: (wallet: string) => void;
}) {
  const [arm, setArm] = useState(false);
  useEffect(() => {
    if (!arm) return;
    const id = setTimeout(() => setArm(false), 5000);
    return () => clearTimeout(id);
  }, [arm]);
  if (!onSave && !onBan) return null;
  return (
    <div className="at-acts">
      {onSave ? (wait
        ? <Action kind="ghost" disabled>Сохранить — после сверки</Action>
        : <Action kind="ghost" onClick={() => onSave(wallet)}>В сохранённые</Action>) : null}
      {onBan ? (
        <Action kind={arm ? "danger" : "ghost"} onClick={() => { if (arm) onBan(wallet); setArm(!arm); }}>
          {arm ? "Точно в бан?" : "В бан"}
        </Action>
      ) : null}
    </div>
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
