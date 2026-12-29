/**
 * Календарь событий, которые двигают рынок: данные и решения центробанков
 * по расписаниям самих ведомств (ФРС, BLS, BEA, Census, Минтруд США, ЕЦБ,
 * Банк Англии, Банк Японии), листинги и делистинги OKX и Bybit, экспирации
 * опционов и фьючерсов CME, разлоки токенов.
 *
 * Сверху — ближайшее важное событие с обратным отсчётом. Ниже — лента по
 * дням: время по часам телефона, вид события цветной меткой и словом,
 * важность точками, подробности одной строкой. Касание раскрывает
 * объяснение и источник; у экспирации — переход к опционам монеты, у
 * разлока — к календарю разлоков, у листинга — к объявлению биржи.
 * Прошедшая неделя — по кнопке. Расчёты и проверка ответа — src/lib/calendar.ts.
 */
import { useEffect, useMemo, useState } from "react";
import { useApp } from "../store/app";
import { t } from "../i18n/t";
import type { DictKey } from "../i18n/types";
import { dateLong, pct, px, usd } from "../lib/format";
import { haptic, openExternal } from "../lib/telegram";
import { fetchCalendar, peekCalendar } from "../lib/api";
import { useNow } from "../lib/tick";
import {
  SRC_NAME, allDay, countdownParts, dayKey, explainKey, groupDays, inKind, isPast, macroKey, pickHero, type CalKind,
} from "../lib/calendar";
import { CoinIcon } from "../components/CoinIcon";
import { Card, Empty, Skeleton } from "../components/ui";
import type { CalEv, CalReply } from "../lib/types";
import { Frame } from "./Screen";

type Lang = Parameters<typeof t>[0];

/** Что это за событие и как оно обычно влияет на крипту — одной-двумя фразами. */
const explain = (lang: Lang, e: CalEv): string => t(lang, explainKey(e));

/** Валюта данных → страна словами: флаг один не все узнают. */
const COUNTRY: Record<string, DictKey> = {
  USD: "cal_cc_usd", EUR: "cal_cc_eur", GBP: "cal_cc_gbp", JPY: "cal_cc_jpy", CNY: "cal_cc_cny", CAD: "cal_cc_cad",
  AUD: "cal_cc_aud", NZD: "cal_cc_nzd", CHF: "cal_cc_chf", All: "cal_cc_all",
};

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
  if (e.k === "list") return null; // объявление биржи — уже случившаяся новость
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
  /* Объявление биржи — как есть, по-английски: в нём тикеры и точное время. */
  if (e.k === "list") return e.title ?? "";
  const key = macroKey(e);
  return key ? t(lang, key) : e.title ?? "";
}

/** Цветная метка вида события: макро, экспирации, разлоки, листинги. */
const mark = (e: CalEv) => (e.k === "fomc" ? "macro" : e.k === "cme" ? "opt" : e.k);

function Row({ lang, e, past, nowSec, today, onOpen }: {
  lang: Lang; e: CalEv; past: boolean; nowSec: number; today: number; onOpen: (e: CalEv) => void;
}) {
  /* Нажатие раскрывает объяснение; у экспирации, разлока и листинга под ним —
     переход к подробностям (вкладка опционов, разлоки, объявление биржи). */
  const tap = e.k === "opt" || e.k === "unl" || (e.k === "list" && Boolean(e.url));
  const [open, setOpen] = useState(false);
  const cd = past ? null : rowCountdown(lang, e, nowSec, today);
  const country = e.cc && COUNTRY[e.cc] ? t(lang, COUNTRY[e.cc]!) : e.cc;
  const body = (
    <>
      {/* Разлок и отчёт без объявленного часа назначены на день — время не пишем. */}
      <span className="cal-time">{allDay(e) ? "" : hm(e.t)}</span>
      <span className={`cal-k ${mark(e)}`} aria-hidden="true" />
      <span className="cal-m">
        <span className="cal-t">
          {e.k === "opt" || e.k === "unl" ? <CoinIcon sym={e.sym ?? ""} size={18} /> : null}
          {e.k === "macro" && e.cc ? <span className="cal-flag" aria-label={e.cc}>{FLAG[e.cc] ?? e.cc}</span> : null}
          {e.k === "list" ? <em className={e.de ? "cal-ex de" : "cal-ex"}>{e.ex}</em> : null}
          <b className={e.k === "list" ? "cal-news" : undefined}>{calTitle(lang, e)}</b>
          <span className={`cal-imp ${e.imp}`} role="img"
            aria-label={t(lang, e.imp === "high" ? "cal_imp_high" : e.imp === "mid" ? "cal_imp_mid" : "cal_imp_low")}>
            <i /><i /><i />
          </span>
        </span>
        {e.k === "macro" ? (
          /* Страна словами; предварительная дата — так и сказано. Кто
             публикует — в раскрытом объяснении. */
          <small>{[country, e.tent ? t(lang, "cal_tent") : ""].filter(Boolean).join(" · ")}</small>
        ) : e.k === "list" ? (
          <small>{t(lang, e.de ? "cal_delist" : "cal_list")}</small>
        ) : e.k === "cme" ? (
          <small>{t(lang, "cal_cme_sub")}</small>
        ) : e.k === "fomc" ? (
          <small>{t(lang, "cal_fomc_sub")}{e.tent ? ` · ${t(lang, "cal_tent")}` : ""}</small>
        ) : e.k === "opt" ? (
          /* Без жаргона: сколько истекает, куда тянет цену (Max Pain) и чьих
             ставок больше (Put/Call). Термины — в объяснении по нажатию. */
          <small>
            {t(lang, "cal_opt_sub", { n: usd(e.n), p: px(e.mp) })}
            {e.pcr ? ` · ${t(lang, e.pcr > 1 ? "cal_opt_dn" : e.pcr < 0.7 ? "cal_opt_up" : "cal_opt_eq")}` : ""}
          </small>
        ) : (
          <small>
            {usd(e.usd)}{e.pct ? ` · ${t(lang, "cal_unl_pct", { x: pct(e.pct, 1, false) })}` : ""}
            {e.name && e.name !== e.sym ? ` · ${e.name}` : ""}
          </small>
        )}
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
          {tap ? (
            <button type="button" className="cal-x-go" onClick={() => { haptic("select"); onOpen(e); }}>
              {t(lang, e.k === "list" ? "cal_x_read" : "cal_x_more")} ›
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export function CalendarScreen() {
  const lang = useApp((s) => s.lang);
  const open = useApp((s) => s.open);
  const setOptSym = useApp((s) => s.setOptSym);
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
  /* Разлок назначен на день, не на час: он «прошёл», только когда кончился день. */
  const past = items.filter((e) => isPast(e, nowSec));
  const next = items.filter((e) => !isPast(e, nowSec));
  const hero = pickHero(next, nowSec);
  const groups = groupDays([...(showPast ? past : []), ...next]);

  const onOpen = (e: CalEv) => {
    if (e.k === "opt" && e.sym) {
      setOptSym(e.sym);
      open("options");
    } else if (e.k === "unl") open("unlocks");
    else if (e.k === "list" && e.url) openExternal(e.url);
  };

  const kinds: [CalKind, DictKey][] = [
    ["all", "cal_f_all"], ["macro", "cal_f_macro"], ["list", "cal_f_list"], ["opt", "cal_f_opt"], ["unl", "cal_f_unl"],
  ];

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
                  nowSec={nowSec} today={today} onOpen={onOpen} />)}
              </Card>
            </section>
          )) : <Empty text={t(lang, "cal_none")} />}

          <div className="op-legend cal-legend">
            <span><i className="cal-k macro" />{t(lang, "cal_f_macro")}</span>
            <span><i className="cal-k opt" />{t(lang, "cal_f_opt")}</span>
            <span><i className="cal-k unl" />{t(lang, "cal_f_unl")}</span>
            <span><i className="cal-k list" />{t(lang, "cal_f_list")}</span>
            <span><span className="cal-imp high" aria-hidden="true"><i /><i /><i /></span>{t(lang, "cal_imp_high")}</span>
          </div>
          <p className="lq-src">{t(lang, "cal_src")}</p>
        </>
      )}
    </Frame>
  );
}
