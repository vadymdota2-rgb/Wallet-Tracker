/**
 * Календарь событий, которые двигают рынок: данные и решения центробанков
 * по расписаниям самих ведомств (ФРС, BLS, BEA, Census, Минтруд США, ЕЦБ,
 * Банк Японии) и экспирации фьючерсов CME на биткоин (по правилам биржи).
 * Бесплатный — Премиум на него не распространяется (решение владельца
 * 29.12.2026); листинги бирж, Банк Англии, экспирации опционов и разлоки
 * убраны: разрешения на их показ нет.
 *
 * Сверху — ближайшее важное событие с обратным отсчётом. Ниже — лента по
 * дням: время по часам телефона, вид события цветной меткой и словом,
 * важность точками, подробности одной строкой. Касание раскрывает
 * объяснение и источник. Прошедшая неделя — по кнопке. Расчёты и проверка
 * ответа — src/lib/calendar.ts.
 */
import { useEffect, useMemo, useState } from "react";
import { useApp } from "../store/app";
import { t } from "../i18n/t";
import type { DictKey } from "../i18n/types";
import { dateLong } from "../lib/format";
import { haptic } from "../lib/telegram";
import { fetchCalendar, peekCalendar } from "../lib/api";
import { useNow } from "../lib/tick";
import {
  SRC_NAME, allDay, countdownParts, dayKey, explainKey, groupDays, inKind, isPast, macroKey, pickHero, type CalKind,
} from "../lib/calendar";
import { Card, Empty, Skeleton } from "../components/ui";
import type { CalEv, CalReply } from "../lib/types";
import { Frame } from "./Screen";

type Lang = Parameters<typeof t>[0];

/** Что это за событие и как оно обычно влияет на крипту — одной-двумя фразами. */
const explain = (lang: Lang, e: CalEv): string => t(lang, explainKey(e));

/** Валюта данных → страна словами: флаг один не все узнают. */
const COUNTRY: Record<string, DictKey> = { USD: "cal_cc_usd", EUR: "cal_cc_eur", JPY: "cal_cc_jpy" };

/** Валюта страны данных → флаг: страну видно сразу, без подписи. */
export const FLAG: Record<string, string> = {
  USD: "🇺🇸", EUR: "🇪🇺", GBP: "🇬🇧", JPY: "🇯🇵", CNY: "🇨🇳", CAD: "🇨🇦", AUD: "🇦🇺", NZD: "🇳🇿", CHF: "🇨🇭", All: "🌍",
};

export { allDay };

function hm(ts: number): string {
  const d = new Date(ts * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function dayTitle(lang: Lang, key: number, today: number): string {
  const diff = Math.round((key - today) / 86400);
  if (diff === 0) return t(lang, "cal_today");
  if (diff === 1) return t(lang, "cal_tomorrow");
  if (diff === -1) return t(lang, "cal_yesterday");
  const d = new Date(key * 1000);
  let wd = "";
  try {
    wd = new Intl.DateTimeFormat(lang, { weekday: "long" }).format(d);
  } catch {
    wd = "";
  }
  return `${dateLong(key)}${wd ? `, ${wd}` : ""}`;
}

/** «через 2 д 4 ч» / «через 3 ч 5 мин» / «через 12 мин 40 с» — в последний
    час отсчёт идёт по секундам, чтобы было видно, что он живой. */
function countdown(lang: Lang, sec: number): string {
  const { d, h, m, s } = countdownParts(sec);
  return d > 0 ? t(lang, "cal_in_dh", { d, h }) : h > 0 ? t(lang, "cal_in_hm", { h, m })
    : t(lang, "cal_in_ms", { m, s });
}

/** Отсчёт в строке: до часа события, а у события дня — сколько дней до него. */
function rowCountdown(lang: Lang, e: CalEv, nowSec: number, today: number): { text: string; soon: boolean } | null {
  if (allDay(e)) {
    const d = Math.round((dayKey(e.t) - today) / 86400);
    return d >= 1 ? { text: t(lang, "cal_in_d", { d }), soon: false } : null;
  }
  const left = e.t - nowSec;
  if (left <= 0) return { text: t(lang, "cal_now"), soon: true };
  return { text: countdown(lang, left), soon: left < 3600 };
}

/** Часовой пояс телефона — по нему показано всё время на экране:
    «Kyiv, UTC+3». */
function zoneLabel(): string {
  const off = -new Date().getTimezoneOffset();
  const hh = Math.floor(Math.abs(off) / 60);
  const mm = Math.abs(off) % 60;
  const utc = `UTC${off >= 0 ? "+" : "−"}${hh}${mm ? `:${String(mm).padStart(2, "0")}` : ""}`;
  let city = "";
  try {
    const z = Intl.DateTimeFormat().resolvedOptions().timeZone ?? "";
    city = z.includes("/") ? z.split("/").pop()!.replace(/_/g, " ") : "";
  } catch {
    city = "";
  }
  return city ? `${city}, ${utc}` : utc;
}

export function calTitle(lang: Lang, e: CalEv): string {
  if (e.k === "fomc") return t(lang, "cal_fomc");
  if (e.k === "opt") return t(lang, "cal_opt", { s: e.sym ?? "" });
  if (e.k === "unl") return t(lang, "cal_unl", { s: e.sym ?? "" });
  /* Отчёт компании — только в выпусках дайджеста до 29.12.2026. */
  if (e.k === "earn") return t(lang, "cal_earn", { s: e.sym ?? "" });
  if (e.k === "cme") return t(lang, "cal_cme");
  const key = macroKey(e);
  return key ? t(lang, key) : e.title ?? "";
}

/** Цветная метка вида события: макро (с решениями ФРС) или экспирация CME. */
const mark = (e: CalEv) => (e.k === "cme" ? "opt" : "macro");

function Row({ lang, e, past, nowSec, today }: {
  lang: Lang; e: CalEv; past: boolean; nowSec: number; today: number;
}) {
  /* Нажатие раскрывает объяснение и источник. */
  const [open, setOpen] = useState(false);
  const cd = past ? null : rowCountdown(lang, e, nowSec, today);
  const country = e.cc && COUNTRY[e.cc] ? t(lang, COUNTRY[e.cc]!) : e.cc;
  const body = (
    <>
      {/* Решение Банка Японии без объявленного часа назначено на день — время не пишем. */}
      <span className="cal-time">{allDay(e) ? "" : hm(e.t)}</span>
      <span className={`cal-k ${mark(e)}`} aria-hidden="true" />
      <span className="cal-m">
        <span className="cal-t">
          {e.k === "macro" && e.cc ? <span className="cal-flag" aria-label={e.cc}>{FLAG[e.cc] ?? e.cc}</span> : null}
          <b>{calTitle(lang, e)}</b>
          <span className={`cal-imp ${e.imp}`} role="img"
            aria-label={t(lang, e.imp === "high" ? "cal_imp_high" : e.imp === "mid" ? "cal_imp_mid" : "cal_imp_low")}>
            <i /><i /><i />
          </span>
        </span>
        {/* Страна словами; кто публикует — в раскрытом объяснении. */}
        <small>{e.k === "macro" ? country : t(lang, e.k === "cme" ? "cal_cme_sub" : "cal_fomc_sub")}</small>
        {cd ? <span className={cd.soon ? "cal-cd soon" : "cal-cd"}>{cd.text}</span> : null}
      </span>
      <span className={open ? "cal-go on" : "cal-go"} aria-hidden="true">⌄</span>
    </>
  );
  const cls = `cal-row${past ? " past" : ""}${e.imp === "high" ? " hi" : ""}`;
  return (
    <div className={open ? "cal-item on" : "cal-item"}>
      <button type="button" className={cls} aria-expanded={open}
        onClick={() => { haptic("select"); setOpen(!open); }}>{body}</button>
      {open ? (
        <div className="cal-x">
          <p>{explain(lang, e)}</p>
          {e.k === "macro" && e.src ? (
            <small>{t(lang, "cal_src_one", { x: SRC_NAME[e.src] ?? e.src })}{e.title ? ` · ${e.title}` : ""}</small>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export function CalendarScreen() {
  const lang = useApp((s) => s.lang);
  const [kind, setKind] = useState<CalKind>("all");
  const [onlyHigh, setOnlyHigh] = useState(false);
  const [showPast, setShowPast] = useState(false);
  const [reply, setReply] = useState<CalReply | null>(() => peekCalendar());
  const [failed, setFailed] = useState(false);
  const now = useNow();

  useEffect(() => {
    void fetchCalendar().then((r) => {
      if (r?.ok) setReply(r);
      else setFailed(true);
    });
  }, []);

  /* Экран открыт долго — календарь подтягивается сам: раз в пять минут и
     сразу, когда приложение снова на виду. */
  useEffect(() => {
    const pull = () => {
      if (document.visibilityState !== "visible") return;
      void fetchCalendar().then((r) => r?.ok && setReply(r));
    };
    const id = window.setInterval(pull, 5 * 60_000);
    document.addEventListener("visibilitychange", pull);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", pull);
    };
  }, []);

  const nowSec = Math.floor(now);
  const today = dayKey(nowSec);
  const items = useMemo(() => (reply?.items ?? []).filter((e) => inKind(e, kind) && (!onlyHigh || e.imp === "high")),
    [reply, kind, onlyHigh]);
  /* Событие дня «прошло», только когда кончился его день. */
  const past = items.filter((e) => isPast(e, nowSec));
  const next = items.filter((e) => !isPast(e, nowSec));
  const hero = pickHero(next, nowSec);
  const groups = groupDays([...(showPast ? past : []), ...next]);

  const kinds: [CalKind, DictKey][] = [["all", "cal_f_all"], ["macro", "cal_f_macro"], ["opt", "cal_f_opt"]];

  return (
    <Frame title={t(lang, "cal_title")}>
      <p className="lq-lead">{t(lang, "cal_sub")}</p>
      <p className="cal-tz">🕐 {t(lang, "cal_tz", { z: zoneLabel() })}</p>
      <p className="cal-tz">👆 {t(lang, "cal_tap_hint")}</p>
      <div className="op-exps" role="tablist">
        {kinds.map(([k, key]) => (
          <button key={k} type="button" role="tab" aria-selected={kind === k} className={kind === k ? "chip on" : "chip"}
            onClick={() => { if (kind !== k) { haptic("select"); setKind(k); } }}>
            {t(lang, key)}
          </button>
        ))}
        <button type="button" aria-pressed={onlyHigh} className={onlyHigh ? "chip on" : "chip"}
          onClick={() => { haptic("select"); setOnlyHigh(!onlyHigh); }}>
          {t(lang, "cal_only_high")}
        </button>
      </div>

      {!reply ? (
        failed ? <Empty text={t(lang, "cal_err")} /> : <Card><Skeleton rows={8} /></Card>
      ) : (
        <>
          {hero ? (
            <Card>
              <div className="cal-hero">
                <small>{t(lang, "cal_next")}</small>
                <b>{calTitle(lang, hero)}</b>
                <span>{dayTitle(lang, dayKey(hero.t), today)}{!allDay(hero) ? `, ${hm(hero.t)}` : ""}</span>
                <em>{countdown(lang, Math.max(60, hero.t - nowSec))}</em>
              </div>
            </Card>
          ) : null}

          {past.length ? (
            <button type="button" className="cal-past" onClick={() => { haptic("select"); setShowPast(!showPast); }}>
              {t(lang, showPast ? "cal_hide_past" : "cal_show_past", { n: past.length })}
            </button>
          ) : null}

          {groups.length ? groups.map(([k, list]) => (
            <section key={k} className="cal-day">
              <h3 className={k === today ? "today" : k < today ? "past" : ""}>{dayTitle(lang, k, today)}</h3>
              <Card>
                {list.map((e, i) => <Row key={`${e.k}-${e.t}-${e.sym ?? e.m ?? e.title}-${i}`} lang={lang} e={e} past={isPast(e, nowSec)}
                  nowSec={nowSec} today={today} />)}
              </Card>
            </section>
          )) : <Empty text={t(lang, "cal_none")} />}

          <div className="op-legend cal-legend">
            <span><i className="cal-k macro" />{t(lang, "cal_f_macro")}</span>
            <span><i className="cal-k opt" />{t(lang, "cal_f_opt")}</span>
            <span><span className="cal-imp high" aria-hidden="true"><i /><i /><i /></span>{t(lang, "cal_imp_high")}</span>
          </div>
          <p className="lq-src">{t(lang, "cal_src")}</p>
        </>
      )}
    </Frame>
  );
}
