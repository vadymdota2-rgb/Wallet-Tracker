/**
 * Макро-глобус: страны окрашены по индексу своей модели (правило владельца
 * 30.12.2026) — пять показателей ОЭСР, Евростата, Всемирного банка и МОТ
 * (инфляция, безработица, рост ВВП, промышленность, опережающий индикатор
 * ОЭСР) относительно нормы самой страны и их движение. Зелёный — хорошо,
 * жёлтый — средне, красный — плохо, серый — данных мало. Модель и цвет
 * считает сервер (wt_macro.py), проверка ответа и математика глобуса —
 * src/lib/macro.ts. Бесплатный — Премиум на него не распространяется.
 *
 * Глобус крутится сам (если человек не просил меньше движения), тянется
 * пальцем по горизонтали (по вертикали страница листается), приближается
 * щипком, колесом мыши, двойным касанием и кнопками «+» и «−» (приближенный
 * тянется во все стороны, на крупном масштабе подписаны страны), касание
 * страны открывает её карточку: индекс и его половины «сейчас» и
 * «движение», фаза цикла по ОЭСР, одной строкой — что улучшается и что
 * ухудшается (с цифрами), и каждый показатель — сейчас и периодом раньше,
 * норма страны и лучше или хуже нормы, улучшается он или ухудшается,
 * откуда данные и где страна среди остальных (подсказкой: у стран разная
 * норма, поэтому цвет — не по месту). Ниже — те же страны списком по цветам: для тех, кто
 * не различает цвета или не видит экран, и для маленьких стран. Над
 * глобусом — поиск страны словами (CountryFind): Enter — глобус
 * поворачивается к ней и приближает её.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../store/app";
import { t } from "../i18n/t";
import type { DictKey } from "../i18n/types";
import { haptic } from "../lib/telegram";
import { fetchMacro, peekMacro } from "../lib/api";
import {
  COLORS, INDS, ISO2, LABEL_ZOOM, findCountry, fitZoom, levelOf, rankOf, whyOf, type MacroSrc, type IndKey, type MacroPhase, center, clampZoom, dragView, hit, invert, pinch, project, ringPath, tally, turnStep, validShapes, wheel, wrap,
  type MacroColor, type Shape,
} from "../lib/macro";
import { Card, Empty, Skeleton } from "../components/ui";
import type { MacroCountry, MacroReply } from "../lib/types";
import { Frame } from "./Screen";
import { MacroSources } from "./MacroSources";

type Lang = Parameters<typeof t>[0];

const FILL: Record<MacroColor | "none", string> = {
  g: "#22c55e", y: "#eab308", r: "#ef4444", n: "#64748b", none: "#1f3550",
};
const COLOR_KEY: Record<MacroColor, DictKey> = { g: "mg_g", y: "mg_y", r: "mg_r", n: "mg_n" };
const IND_KEY: Record<string, DictKey> = {
  cpi: "mg_i_cpi", une: "mg_i_une", gdp: "mg_i_gdp", ip: "mg_i_ip", cli: "mg_i_cli",
};
/** Наклон глобуса (широта центра) и скорость вращения, градусов в секунду. */
const TILT = 20;
const SPEED = 6;
/** Чёткость холста — не больше ×3: на телефонах ×3,5–×4 разница не видна
 *  глазом, а пикселей (и работы на кадр) было бы почти вдвое больше. */
const MAX_DPR = 3;
/** Кадр, когда глобус крутится сам, — не чаще 30 в секунду, мс. */
const AUTO_FRAME = 1000 / 30 - 2;
/** Сколько ждать после касания, прежде чем глобус снова поедет сам, мс. */
const IDLE = 4000;
/** Меньше этого сдвиг пальца — касание, а не перетаскивание, px. */
const TAP = 6;

/** Названия стран — один Intl.DisplayNames на язык (создавать его на каждое
 *  название дорого: сортировка списка звала бы его тысячи раз). */
const NAMERS = new Map<string, Intl.DisplayNames | null>();
function countryName(lang: Lang, iso3: string): string {
  const iso2 = ISO2[iso3];
  if (!NAMERS.has(lang)) {
    try {
      NAMERS.set(lang, new Intl.DisplayNames([lang], { type: "region" }));
    } catch {
      NAMERS.set(lang, null);
    }
  }
  try {
    return (iso2 && NAMERS.get(lang)?.of(iso2)) || iso3;
  } catch {
    return iso3;
  }
}

/** Названия всех стран на языке lang (style "short" — «США», «UK»); нет
 *  Intl.DisplayNames — пусто: поиск тогда — по кодам и английским. */
function regionNames(lang: string, style: "long" | "short"): Record<string, string> {
  try {
    const d = new Intl.DisplayNames([lang], { type: "region", style });
    return Object.fromEntries(Object.keys(ISO2).map((k) => [k, d.of(ISO2[k]!) ?? ""]));
  } catch {
    return {};
  }
}

/** Поиск страны словами (для тех, кто не знает карты): Enter — глобус
 *  поворачивается к стране и приближает её, под глобусом — её карточка. */
function CountryFind({ lang, names, known, onFind }: {
  lang: Lang; names: Record<string, string>; known: ReadonlySet<string>; onFind: (code: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [miss, setMiss] = useState(false);
  const lists = useMemo(() => [names, regionNames(lang, "short"), regionNames("en", "long"), regionNames("en", "short")],
    [lang, names]);
  const options = useMemo(() => {
    const by = new Intl.Collator(lang);
    return [...new Set(Object.values(names))].filter((n) => n && !/^[A-Z]{3}$/.test(n)).sort(by.compare);
  }, [lang, names]);
  return (
    <form className="mg-find" role="search" onSubmit={(e) => {
      e.preventDefault();
      const code = findCountry(query, lists, known);
      setMiss(!code && query.trim() !== "");
      if (!code) return;
      haptic("select");
      setQuery(names[code] ?? query);
      // Клавиатура телефона закрывается — глобус и карточка видны.
      (e.currentTarget.querySelector("input") as HTMLInputElement | null)?.blur();
      onFind(code);
    }}>
      <input type="search" value={query} list="mg-names" maxLength={60}
        onChange={(e) => { setQuery(e.target.value); setMiss(false); }}
        placeholder={t(lang, "mg_find")} aria-label={t(lang, "mg_find")} enterKeyHint="search"
        autoComplete="off" autoCorrect="off" spellCheck={false} aria-invalid={miss || undefined} />
      <datalist id="mg-names">{options.map((n) => <option key={n} value={n} />)}</datalist>
      <button type="submit">{t(lang, "mg_find_go")}</button>
      {miss ? <p className="mg-find-miss" role="status">{t(lang, "mg_find_none")}</p> : null}
    </form>
  );
}

/** «Когда данные получены» (Евростат просит дату): at ответа — когда скачан
 *  самый старый из наборов, давших показатели. */
function dayLabel(lang: Lang, at: number): string {
  try {
    return new Intl.DateTimeFormat(lang, { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(at * 1000);
  } catch {
    return new Date(at * 1000).toISOString().slice(0, 10);
  }
}

/** Флаг из двух букв кода (региональные символы Юникода). */
const flag = (iso3: string): string =>
  [...(ISO2[iso3] ?? "")].map((c) => String.fromCodePoint(0x1f1a5 + c.charCodeAt(0))).join("");

/** «2026-11» → «нояб. 2026», «2026-Q3» → «3-й кв. 2026». */
function periodLabel(lang: Lang, at: string): string {
  const [y, m] = at.split("-");
  // Квартал — на языке человека («3-й кв. 2026», «T3 2026», «2026年第3季度»), не «Q3» на всех.
  if (m?.startsWith("Q")) return t(lang, "mg_q", { q: m.slice(1), y: y ?? "" });
  try {
    return new Intl.DateTimeFormat(lang, { month: "short", year: "numeric", timeZone: "UTC" })
      .format(Date.UTC(Number(y), Number(m) - 1, 1));
  } catch {
    return at;
  }
}

function num(lang: Lang, v: number, pct: boolean): string {
  let s = v.toFixed(1);
  try {
    s = new Intl.NumberFormat(lang, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(v);
  } catch {
    /* язык без форматов чисел — как есть */
  }
  return pct ? `${s}\u00a0%` : s;
}

/** Пункты «Как читать глобус» — по порядку. */
const HOW: readonly DictKey[] = [
  "mg_how_1", "mg_how_2", "mg_how_3", "mg_how_4", "mg_how_5", "mg_how_6", "mg_how_7", "mg_how_8", "mg_how_9",
];
const SRC_KEY: Record<MacroSrc, DictKey> = { oecd: "mg_from_oecd", estat: "mg_from_estat", wb: "mg_from_wb", ilo: "mg_from_ilo" };
const LEVEL_KEY: Record<"-1" | "0" | "1", DictKey> = { "-1": "mg_lv_bad", "0": "mg_lv_ok", "1": "mg_lv_good" };

/** Индекс или его половина: число и полоска 0–100. */
function Meter({ lang, name, x, big }: { lang: Lang; name: string; x: number; big?: boolean }) {
  return (
    <div className={big ? "mg-meter big" : "mg-meter"}>
      <span>{name}</span>
      <b>{x}</b>
      <small>{t(lang, "mg_of")}</small>
      <i aria-hidden="true"><em style={{ width: `${x}%` }} /></i>
    </div>
  );
}
const PHASE_KEY: Record<MacroPhase, DictKey> = { up: "mg_ph_up", slow: "mg_ph_slow", down: "mg_ph_down", rec: "mg_ph_rec" };
const SHORT_KEY: Record<IndKey, DictKey> = {
  cpi: "mg_s_cpi", une: "mg_s_une", gdp: "mg_s_gdp", ip: "mg_s_ip", cli: "mg_s_cli",
};
const PCT: Record<IndKey, boolean> = Object.fromEntries(INDS) as Record<IndKey, boolean>;

/** «инфляция 3,7 → 3,4 %, безработица 4,1 → 4,0 %» — для строки «почему». */
function whyList(lang: Lang, c: MacroCountry, keys: IndKey[]): string {
  return keys.map((k) => {
    const ind = c.i[k]!;
    // Неразрывные пробелы: «2,3 → 1,1 %» не рвётся на две строки.
    return `${t(lang, SHORT_KEY[k])} ${num(lang, ind.p, false)}\u00a0→\u00a0${num(lang, ind.v, PCT[k])}`;
  }).join(", ");
}

function CountryCard({ lang, code, c, reply }: { lang: Lang; code: string; c: MacroCountry | undefined; reply: MacroReply }) {
  const why = c ? whyOf(c) : null;
  return (
    <Card>
      <div className="mg-card" aria-live="polite">
        <div className="mg-head">
          <span className="mg-flag" aria-hidden="true">{flag(code)}</span>
          <b>{countryName(lang, code)}</b>
          {c ? <em className={`mg-badge ${c.c}`}>{t(lang, COLOR_KEY[c.c])}</em> : null}
        </div>
        {c ? (
          <>
            {c.x !== undefined ? (
              <div className={`mg-index ${c.c}`}>
                <Meter lang={lang} name={t(lang, "mg_idx")} x={c.x} big />
                {c.xl !== undefined ? <Meter lang={lang} name={t(lang, "mg_xl")} x={c.xl} /> : null}
                {c.xm !== undefined ? <Meter lang={lang} name={t(lang, "mg_xm")} x={c.xm} /> : null}
              </div>
            ) : null}
            {/* Почему такой цвет — сначала главное, с цифрами. */}
            <div className="mg-why">
              {c.ph ? <p className={`mg-phase ${c.ph}`}>{t(lang, "mg_phase", { x: t(lang, PHASE_KEY[c.ph]) })}</p> : null}
              {why?.up.length ? <p className="mg-why-up">{t(lang, "mg_why_up", { x: whyList(lang, c, why.up) })}</p> : null}
              {why?.dn.length ? <p className="mg-why-dn">{t(lang, "mg_why_dn", { x: whyList(lang, c, why.dn) })}</p> : null}
            </div>
            <ul className="mg-inds">
              {INDS.map(([k, pct]) => {
                const ind = c.i[k];
                const rank = ind ? rankOf(reply, code, k) : null;
                const lv = ind ? levelOf(ind) : null;
                return (
                  <li key={k} className={ind ? `mg-ind d${ind.d + 1}` : "mg-ind miss"}>
                    <span className="mg-ind-n">{t(lang, IND_KEY[k]!)}</span>
                    {ind ? (
                      <>
                        <b>{num(lang, ind.v, pct)}</b>
                        <small>
                          {t(lang, "mg_was", { x: num(lang, ind.p, pct), d: periodLabel(lang, ind.pat) })} → {periodLabel(lang, ind.at)}
                          {rank !== null ? <span className="mg-rank"> · {t(lang, "mg_rank", { p: rank })}</span> : null}
                        </small>
                        <small className="mg-norm">
                          {ind.n !== undefined && lv !== null ? (
                            <span className={`mg-lv l${lv + 1}`}>
                              {t(lang, "mg_norm", { x: num(lang, ind.n, pct) })} — {t(lang, LEVEL_KEY[String(lv) as "-1" | "0" | "1"])} ·{" "}
                            </span>
                          ) : null}
                          <span className="mg-from">{t(lang, SRC_KEY[ind.s])}</span>
                        </small>
                        <span className="mg-mark">
                          <i aria-hidden="true" />
                          {t(lang, ind.d > 0 ? "mg_good" : ind.d < 0 ? "mg_bad" : "mg_flat")}
                        </span>
                      </>
                    ) : (
                      <small>{t(lang, "mg_miss")}</small>
                    )}
                  </li>
                );
              })}
            </ul>
          </>
        ) : (
          <p className="mg-none">{t(lang, "mg_none")}</p>
        )}
      </div>
    </Card>
  );
}

function Globe({ shapes, reply, sel, onPick, label, names, lang, focus }: {
  shapes: Shape[]; reply: MacroReply; sel: string; onPick: (code: string) => void; label: string;
  names: Record<string, string>; lang: Lang; focus: { code: string; n: number } | null;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const view = useRef({ lon: 10, lat: TILT, k: 1, kTo: 1, touched: 0, target: null as [number, number] | null });
  // Пальцы на глобусе: id → точка; щипок — по двум первым.
  const fingers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{ x: number; y: number; lon: number; lat: number; moved: boolean; d0: number; k0: number; at: number } | null>(null);
  const lastTap = useRef({ t: 0, x: 0, y: 0 });
  const [zoomed, setZoomed] = useState(false);

  // Выбранная страна — поворот к ней (плавно, в кадрах рисования).
  useEffect(() => {
    // Пустой выбор — не страна: у стран без данных код тоже пустой.
    const s = sel ? shapes.find((x) => x.id === sel) : undefined;
    if (s) view.current.target = center(s);
  }, [sel, shapes]);

  // Найдена поиском — ещё и приблизить, чтобы страна была крупно (n — новый
  // поиск той же страны тоже приближает заново).
  useEffect(() => {
    const s = focus ? shapes.find((x) => x.id === focus.code) : undefined;
    if (!s) return;
    view.current.target = center(s);
    setZoom(fitZoom(s));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus, shapes]);

  // Центр каждой страны — один раз на контуры (подписи на крупном масштабе);
  // размер (точек в самом длинном контуре) — чья подпись важнее, когда тесно.
  const centers = useMemo(() => new Map(shapes.map((s) => [s, center(s)] as const)), [shapes]);
  const sizes = useMemo(() => new Map(shapes.map((s) => [s, Math.max(0, ...s.r.map((r) => r.length))] as const)), [shapes]);

  useEffect(() => {
    const cv = ref.current;
    if (!cv) return undefined;
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    let raf = 0;
    let last = performance.now();
    // Что нарисовано в прошлом кадре: не изменилось — кадр не рисуем (глобус
    // стоит — не тратим батарею на те же 177 контуров 60 раз в секунду).
    let drawn = "";
    let drawnAt = 0;
    // Фон океана (градиент на весь круг — самое дорогое в кадре) — один раз на размер.
    let ocean: { key: string; img: HTMLCanvasElement } | null = null;
    const draw = (now: number) => {
      // Следующий кадр — сразу: сбой одного кадра не останавливает глобус
      // навсегда (31.12.2026: на телефоне после поиска глобус чернел).
      raf = requestAnimationFrame(draw);
      const ctx = cv.getContext("2d");
      const v = view.current;
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      // Масштаб — плавно к цели (кнопки, колесо, двойное касание).
      v.k += (v.kTo - v.k) * (still ? 1 : Math.min(1, dt * 10));
      if (v.target) {
        const step = turnStep(v.lon, v.lat, v.target, still ? 1 : Math.min(1, dt * 4));
        [v.lon, v.lat] = [step.lon, step.lat];
        if (step.done) v.target = null;
      }
      // Сам по себе глобус крутится медленно — 30 кадров в секунду глазу
      // хватает, а работы (и батареи) вдвое меньше; палец и зум — каждый кадр.
      const auto = !v.target && !still && !gesture.current && !sel && v.k < 1.05 && now - v.touched > IDLE
        && Math.abs(v.kTo - v.k) < 1e-3;
      if (auto) v.lon = wrap(v.lon + SPEED * dt);
      const dpr = Math.min(MAX_DPR, window.devicePixelRatio || 1);
      const w = cv.clientWidth;
      // Холст схлопнулся (Telegram сжимает окно, пока закрывается клавиатура):
      // рисовать некуда — ждём, а когда размер вернётся, кадр нарисуется заново.
      if (w < 1) {
        drawn = "";
        return;
      }
      const key = `${v.lon},${v.lat},${v.k},${w},${dpr}`;
      if (ctx && key !== drawn && !(auto && now - drawnAt < AUTO_FRAME)) {
        drawn = key;
        drawnAt = now;
        if (cv.width !== Math.round(w * dpr)) {
          cv.width = Math.round(w * dpr);
          cv.height = Math.round(w * dpr);
        }
        const R = (w / 2) * 0.96 * v.k;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, w);
        const okey = `${cv.width},${R}`;
        if (ocean?.key !== okey) {
          const img = ocean?.img ?? document.createElement("canvas");
          img.width = cv.width;
          img.height = cv.height;
          const o = img.getContext("2d");
          if (o) {
            o.setTransform(dpr, 0, 0, dpr, 0, 0);
            o.beginPath();
            o.arc(w / 2, w / 2, R, 0, Math.PI * 2);
            const g = o.createRadialGradient(w / 2 - R / 3, w / 2 - R / 3, R / 8, w / 2, w / 2, R);
            g.addColorStop(0, "#14365c");
            g.addColorStop(1, "#071a2e");
            o.fillStyle = g;
            o.fill();
          }
          ocean = { key: okey, img };
        }
        ctx.drawImage(ocean.img, 0, 0, w, w);
        ctx.save();
        // Сбой посреди кадра не оставляет обрезку круга на следующие кадры.
        try {
          ctx.beginPath();
          ctx.arc(w / 2, w / 2, R, 0, Math.PI * 2);
          ctx.clip();
          // Страны одного цвета — одним контуром и одной заливкой (5 заливок на
          // кадр вместо 177), границы — одной обводкой; выбранная — поверх.
          const fills = new Map<string, Path2D>();
          const borders = new Path2D();
          const chosen = new Path2D();
          const labels: [string, number, number, number][] = [];
          for (const s of shapes) {
            const col = (s.id ? reply.countries[s.id]?.c : undefined) ?? "none";
            const path = new Path2D();
            let any = false;
            for (const ring of s.r) {
              const pts = ringPath(ring, v.lon, v.lat);
              if (!pts) continue;
              any = true;
              pts.forEach(([x, y], k) => (k ? path.lineTo(w / 2 + x * R, w / 2 - y * R) : path.moveTo(w / 2 + x * R, w / 2 - y * R)));
              path.closePath();
            }
            if (!any) continue;
            if (!fills.has(col)) fills.set(col, new Path2D());
            fills.get(col)!.addPath(path);
            (s.id && s.id === sel ? chosen : borders).addPath(path);
            if (s.id && v.k >= LABEL_ZOOM) {
              const [cl, ct] = centers.get(s) ?? center(s);
              const p = project(cl, ct, v.lon, v.lat);
              // Выбранная страна — всегда первой, дальше — крупные.
              if (p.front) labels.push([names[s.id] ?? s.id, w / 2 + p.x * R, w / 2 - p.y * R, s.id === sel ? Infinity : sizes.get(s) ?? 0]);
            }
          }
          for (const [col, path] of fills) {
            ctx.fillStyle = FILL[col as MacroColor | "none"];
            ctx.fill(path, "evenodd");
          }
          ctx.lineWidth = 0.6;
          ctx.strokeStyle = "rgba(255,255,255,0.28)";
          ctx.stroke(borders);
          ctx.lineWidth = 2;
          ctx.strokeStyle = "#ffffff";
          ctx.stroke(chosen);
          // Подписи стран — поверх всех контуров, с тёмной обводкой (читаются на любом цвете).
          ctx.font = "600 11px system-ui, sans-serif";
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.lineJoin = "round";
          // Подписи не налезают друг на друга: тесно — мелкая страна без
          // подписи (её видно в карточке и в списке ниже).
          const placed: [number, number, number, number][] = [];
          labels.sort((a, b) => b[3] - a[3]);
          for (const [text, x, y] of labels) {
            if (x < 0 || x > w || y < 0 || y > w) continue;
            const half = ctx.measureText(text).width / 2 + 2;
            const box: [number, number, number, number] = [x - half, y - 8, x + half, y + 8];
            if (placed.some((b) => box[0] < b[2] && b[0] < box[2] && box[1] < b[3] && b[1] < box[3])) continue;
            placed.push(box);
            ctx.lineWidth = 3;
            ctx.strokeStyle = "rgba(4,12,24,0.85)";
            ctx.strokeText(text, x, y);
            ctx.fillStyle = "#ffffff";
            ctx.fillText(text, x, y);
          }
        } finally {
          ctx.restore();
        }
        ctx.beginPath();
        ctx.arc(w / 2, w / 2, R, 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(120,180,255,0.35)";
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    };
    raf = requestAnimationFrame(draw);
    // Колесо мыши — приблизить и отдалить (обработчик не пассивный: страница при этом не листается).
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      setZoom(wheel(view.current.kTo, e.deltaY));
    };
    cv.addEventListener("wheel", onWheel, { passive: false });
    return () => {
      cancelAnimationFrame(raf);
      cv.removeEventListener("wheel", onWheel);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shapes, reply, sel, names, centers, sizes]);

  const setZoom = (k: number) => {
    const v = view.current;
    v.kTo = clampZoom(k);
    v.touched = performance.now();
    setZoomed(v.kTo > 1.05);
  };
  /** Точка экрана → доли радиуса и радиус в px (с масштабом). */
  const point = (x: number, y: number, rect: DOMRect) => {
    const R = (rect.width / 2) * 0.96 * view.current.k;
    return { x: (x - rect.left - rect.width / 2) / R, y: -(y - rect.top - rect.height / 2) / R, R };
  };
  const spread = () => {
    const [a, b] = [...fingers.current.values()];
    return a && b ? Math.hypot(a.x - b.x, a.y - b.y) : 0;
  };

  return (
    <div className="mg-stage">
      <canvas
        ref={ref}
        className={zoomed ? "mg-globe zoomed" : "mg-globe"}
        role="img"
        aria-label={label}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture?.(e.pointerId);
          fingers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
          const v = view.current;
          gesture.current = { x: e.clientX, y: e.clientY, lon: v.lon, lat: v.lat, moved: fingers.current.size > 1,
            d0: spread(), k0: v.kTo, at: performance.now() };
          v.touched = performance.now();
          v.target = null;
        }}
        onPointerMove={(e) => {
          const gs = gesture.current;
          if (!gs || !fingers.current.has(e.pointerId)) return;
          fingers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
          const v = view.current;
          v.touched = performance.now();
          if (fingers.current.size > 1) {
            // Щипок: масштаб — по расстоянию между пальцами.
            if (!gs.d0) Object.assign(gs, { d0: spread(), k0: v.kTo });
            v.kTo = v.k = pinch(gs.k0, gs.d0, spread());
            setZoomed(v.kTo > 1.05);
            return;
          }
          const dx = e.clientX - gs.x;
          const dy = e.clientY - gs.y;
          if (Math.abs(dx) + Math.abs(dy) > TAP) gs.moved = true;
          if (!gs.moved) return;
          const R = point(e.clientX, e.clientY, e.currentTarget.getBoundingClientRect()).R;
          // Не приближен — тянется только по кругу (вертикально листается страница).
          [v.lon, v.lat] = dragView(gs.lon, gs.lat, dx, v.k > 1.05 ? dy : 0, R);
        }}
        onPointerUp={(e) => {
          const gs = gesture.current;
          fingers.current.delete(e.pointerId);
          view.current.touched = performance.now();
          if (fingers.current.size) {
            // Один палец остался после щипка — дальше он тянет, а не щиплет.
            const [f] = [...fingers.current.values()];
            if (gs && f) Object.assign(gs, { x: f.x, y: f.y, lon: view.current.lon, lat: view.current.lat, d0: 0 });
            return;
          }
          gesture.current = null;
          if (!gs || gs.moved) return;
          const now = performance.now();
          const rect = e.currentTarget.getBoundingClientRect();
          const p = point(e.clientX, e.clientY, rect);
          const ll = invert(p.x, p.y, view.current.lon, view.current.lat);
          const lt = lastTap.current;
          lastTap.current = { t: now, x: e.clientX, y: e.clientY };
          // Двойное касание — приблизить к этому месту.
          if (now - lt.t < 320 && Math.hypot(e.clientX - lt.x, e.clientY - lt.y) < 24) {
            if (ll) view.current.target = ll;
            setZoom(view.current.kTo * 2);
            return;
          }
          const code = ll ? hit(shapes, ll[0], ll[1]) : "";
          if (code) {
            haptic("select");
            onPick(code);
          }
        }}
        onPointerCancel={(e) => {
          fingers.current.delete(e.pointerId);
          if (!fingers.current.size) gesture.current = null;
        }}
      />
      <div className="mg-zoom">
        <button type="button" aria-label={t(lang, "mg_zoom_in")} onClick={() => { haptic("select"); setZoom(view.current.kTo * 1.6); }}>+</button>
        <button type="button" aria-label={t(lang, "mg_zoom_out")} onClick={() => { haptic("select"); setZoom(view.current.kTo / 1.6); }}>−</button>
        {zoomed ? (
          <button type="button" aria-label={t(lang, "mg_zoom_reset")}
            onClick={() => { haptic("select"); setZoom(1); view.current.target = [view.current.lon, TILT]; }}>⤢</button>
        ) : null}
      </div>
    </div>
  );
}

export function MacroScreen() {
  const lang = useApp((s) => s.lang);
  const [reply, setReply] = useState<MacroReply | null>(() => peekMacro());
  const [failed, setFailed] = useState(false);
  const [shapes, setShapes] = useState<Shape[]>([]);
  const [sel, setSel] = useState("");
  const [focus, setFocus] = useState<{ code: string; n: number } | null>(null);

  useEffect(() => {
    void fetchMacro().then((r) => {
      if (r?.ok) setReply(r);
      else setFailed(true);
    });
    // Контуры стран — отдельным файлом: грузятся, только когда открыт глобус.
    void import("../assets/globe.json").then((m) => setShapes(validShapes(m.default)));
  }, []);

  const count = useMemo(() => (reply ? tally(reply) : null), [reply]);
  const names = useMemo(() => Object.fromEntries(Object.keys(ISO2).map((k) => [k, countryName(lang, k)])), [lang]);
  const groups = useMemo(() => {
    if (!reply) return [];
    const by = new Intl.Collator(lang);
    return COLORS.map((c) => [c, Object.keys(reply.countries).filter((k) => reply.countries[k]!.c === c)
      .sort((a, b) => by.compare(names[a] ?? a, names[b] ?? b))] as const);
  }, [reply, lang, names]);
  const pick = (code: string) => setSel((s) => (s === code ? "" : code));
  const known = useMemo(() => new Set(reply ? Object.keys(reply.countries) : []), [reply]);
  const find = (code: string) => {
    setSel(code);
    setFocus((f) => ({ code, n: (f?.n ?? 0) + 1 }));
  };
  const label = count
    ? `${t(lang, "mg_title")}: ${COLORS.map((c) => `${t(lang, COLOR_KEY[c])} — ${count[c]}`).join(", ")}`
    : t(lang, "mg_title");

  return (
    <Frame title={t(lang, "mg_title")}>
      <p className="lq-lead">{t(lang, "mg_sub")}</p>
      {!reply ? (
        failed ? <Empty text={t(lang, "mg_err")} /> : <Card><Skeleton rows={8} /></Card>
      ) : (
        <>
          {/* Сервер не ответил, а на экране — копия с телефона: так и сказано. */}
          {failed ? <p className="lq-stale" role="status">{t(lang, "mg_old", { d: dayLabel(lang, reply.at) })}</p> : null}
          <CountryFind lang={lang} names={names} known={known} onFind={find} />
          <div className="mg-wrap">
            {shapes.length ? (
              <Globe shapes={shapes} reply={reply} sel={sel} onPick={pick} label={label} names={names} lang={lang} focus={focus} />
            ) : <div className="mg-globe mg-wait" aria-hidden="true" />}
          </div>
          <div className="mg-legend">
            {COLORS.map((c) => (
              <span key={c}><i className={`mg-dot ${c}`} />{t(lang, COLOR_KEY[c])} · {count?.[c] ?? 0}</span>
            ))}
          </div>
          {/* Как читать глобус — сразу под легендой, а не в конце страницы:
              цвет, блоки, фаза, пример «зелёная, но замедление», место среди
              стран, чего глобус не говорит, свежесть данных. */}
          <details className="lq-how mg-how">
            <summary>{t(lang, "mg_how_t")}</summary>
            <ul>
              {HOW.map((k) => <li key={k}>{t(lang, k)}</li>)}
            </ul>
          </details>
          <p className="cal-tz">👆 {t(lang, "mg_tap")}</p>
          <p className="cal-tz">🔍 {t(lang, "mg_zoom_hint")}</p>
          {sel ? <CountryCard lang={lang} code={sel} c={reply.countries[sel]} reply={reply} /> : null}
          {groups.map(([c, list]) => (list.length ? (
            <section key={c} className="mg-group">
              <h3><i className={`mg-dot ${c}`} />{t(lang, COLOR_KEY[c])}</h3>
              <div className="mg-chips">
                {list.map((k) => (
                  <button key={k} type="button" aria-pressed={sel === k} className={sel === k ? "chip on" : "chip"}
                    onClick={() => { haptic("select"); pick(k); }}>
                    <span aria-hidden="true">{flag(k)}</span> {names[k] ?? k}
                  </button>
                ))}
              </div>
            </section>
          ) : null))}
          <p className="lq-src">{t(lang, "mg_src")}</p>
          <p className="lq-src mg-got">{t(lang, "mg_got", { d: dayLabel(lang, reply.at) })}</p>
          <MacroSources />
        </>
      )}
    </Frame>
  );
}
