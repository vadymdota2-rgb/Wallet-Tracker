"""Календарь событий, которые двигают рынок, — отдельный модуль API (/api/calendar).

Календарь бесплатный (решение владельца 29.12.2026: Премиум на него не
распространяется), в нём только макро (данные и решения центробанков —
экспирации, листинги, разлоки убраны) и только то, что разрешено
показывать без договорённостей:
  macro — расписания самих ведомств: США — BLS (занятость, инфляция CPI и
          PPI, вакансии JOLTS), BEA (ВВП, расходы и инфляция PCE, торговый
          баланс), Census (розничные продажи, заказы товаров длительного
          пользования, жильё), заявки на пособие (Минтруд США, по его
          правилу: четверг 8:30 по Нью-Йорку, в праздник — среда) и протоколы
          ФРС (по её правилу: через три недели после решения, 14:00);
          решения ЕЦБ, Банка Японии, Банка Канады, Резервного банка
          Австралии и Швейцарского национального банка — с их сайтов;
  fomc  — решения ФРС с её сайта (запасной список — CAL_FOMC).
Прошедшая неделя тоже в ответе — приложение показывает её по кнопке.

Права (проверено 29.12.2026, README «Календарь событий»):
  - ФРС, BLS, BEA, Census, Минтруд США — сайты правительства США,
    общественное достояние; просят указывать источник — он указан;
  - ЕЦБ: информацию сайта можно свободно использовать, точно и со ссылкой
    на ЕЦБ как источник;
  - Банк Японии: копировать можно с указанием источника, кроме копирования
    в коммерческих целях — календарь бесплатный, источник назван;
  - Банк Канады: воспроизводить можно без особого разрешения, точно, с
    указанием источника и без намёка на одобрение банка;
  - Резервный банк Австралии: материалы сайта — CC BY 4.0 (с указанием РБА);
  - Швейцарский национальный банк: использовать можно в некоммерческих
    целях со ссылкой на источник — календарь бесплатный, источник назван;
  - убрано всё, на что разрешения нет: ForexFactory и Nasdaq (с ними —
    прогнозы аналитиков и отчёты компаний), Binance, листинги OKX и Bybit
    (их условия запрещают показ без письменного согласия), Банк Англии
    (повторное использование — только с их разрешения; запрос подан),
    экспирации опционов (данные Deribit и OKX — ждём их ответа) и разлоки
    (часть расписаний собрана по платным агрегаторам). Экспирации CME (их
    дату модуль считал сам по правилам биржи) убраны: это не макро.

Сеть — как у wt_fng: только https и только к HOSTS, без перенаправлений и
прокси из окружения, TLS не ниже 1.2, ответ ограничен по размеру и по
времени целиком; разбор — без NaN, бесконечностей и сверхглубокой
вложенности; в журнал — без управляющих символов. Текст источников наружу
не уходит ни одного слова: название события — наше (MACRO_NAMES), время —
число. Снаружи модуль ничего не принимает: у /api/calendar нет параметров.
Какой код в модуле допустим, проверяет tests/test_calendar_policy.py.

Модуль ни от чего в whale_api не зависит: сеть — через _fetch (тесты
подменяют только её), часы — через _now.
"""
from __future__ import annotations

import calendar
import contextlib
import html
import http.client
import json
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

if TYPE_CHECKING:  # pragma: no cover — только для mypy, при запуске не выполняется
    from collections.abc import Callable

DAY = 86400
HOUR = 3600
# Ответ живёт в кэше столько, с (приложение держит столько же).
TTL = 300.0
# Расписания ведомств меняются редко — перечитываем раз в столько, с; не
# ответило ведомство — снова через RETRY, а пока — прошлое расписание.
SCHED_TTL = 6 * 3600.0
RETRY = 900.0
# Окно ленты: неделя назад и полтора месяца вперёд.
PAST_DAYS = 7
DAYS = 45
# Бюджет одной сборки и предел на один запрос, с.
BUDGET = 40.0
HOP = 20.0
MIN_LEFT = 0.2
LOG_MAX = 300
CHUNK = 65_536
# Предел ответа источника, байт (страницы ведомств — 40–170 КБ).
PAGE_MAX = 2 << 20
# Правдоподобное время события, unix с.
T_MIN, T_MAX = 1_600_000_000, 2_200_000_000

NY = ZoneInfo("America/New_York")
FRANKFURT = ZoneInfo("Europe/Berlin")
TOKYO = ZoneInfo("Asia/Tokyo")
TORONTO = ZoneInfo("America/Toronto")
SYDNEY = ZoneInfo("Australia/Sydney")
ZURICH = ZoneInfo("Europe/Zurich")

FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
BLS_URL = "https://www.bls.gov/schedule/news_release/bls.ics"
BEA_URL = "https://apps.bea.gov/API/signup/release_dates.json"
CENSUS_URL = "https://www.census.gov/economic-indicators/calendar-listview.html"
ECB_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
BOJ_URL = "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm"
BOC_URL = "https://www.bankofcanada.ca/press/upcoming-events/"
RBA_URL = "https://www.rba.gov.au/schedules-events/board-meeting-schedules.html"
SNB_URL = "https://www.snb.ch/en/services-events/digital-services/event-schedule"

HOSTS = frozenset({"www.federalreserve.gov", "www.bls.gov", "apps.bea.gov", "www.census.gov",
                   "www.ecb.europa.eu", "www.boj.or.jp", "www.bankofcanada.ca", "www.rba.gov.au", "www.snb.ch"})
SCHEMES = frozenset({"https"})
# BLS отвечает 403 запросу без контакта в User-Agent. Контакт — из окружения
# службы (тот же WT_SEC_UA, что у запросов к SEC); нет его — расписания BLS
# нет, причина в журнале. В журнал заголовок не пишется.
UA = "wallet-tracker/1.0"
UA_ENV = "WT_SEC_UA"
UA_HOSTS = frozenset({"www.bls.gov"})

# Решения ФРС — запасной список (сайт ФРС не ответил): день и час UTC
# объявления (14:00 по Нью-Йорку). По сайту ФРС на 29.12.2026: в 2027 году
# последнее заседание — 16–17 ноября.
CAL_FOMC = (
    ("2027-01-27", 19), ("2027-03-17", 18), ("2027-04-28", 18), ("2027-06-09", 18),
    ("2027-07-28", 18), ("2027-09-15", 18), ("2027-10-27", 18), ("2027-11-17", 19),
)

# Название события — наше, по коду (приложение переводит код на 16 языков);
# от источника наружу не уходит ни одного слова.
MACRO_NAMES = {
    "cpi": "Consumer Price Index", "ppi": "Producer Price Index", "nfp": "Employment Situation",
    "jolts": "Job Openings and Labor Turnover", "claims": "Initial Jobless Claims",
    "gdp": "Gross Domestic Product", "pce": "Personal Income and Outlays (PCE)",
    "trade": "International Trade in Goods and Services", "retail": "Retail Sales",
    "durable": "Durable Goods Orders", "housing": "New Residential Construction / Sales",
    "minutes": "FOMC Minutes", "rate": "Interest Rate Decision",
}
# Что брать из расписаний и как важно это для крипты: важное — инфляция,
# занятость, ВВП, розница, решения крупных центробанков; среднее — остальное.
BLS_PICK = {"Employment Situation": ("nfp", "high"), "Consumer Price Index": ("cpi", "high"),
            "Producer Price Index": ("ppi", "high"), "Job Openings and Labor Turnover Survey": ("jolts", "high")}
BEA_PICK = {"Gross Domestic Product": ("gdp", "high"), "Personal Income and Outlays": ("pce", "high"),
            "U.S. International Trade in Goods and Services": ("trade", "mid")}
CENSUS_PICK = (("Advance Monthly Sales for Retail and Food Services", "retail", "high"),
               ("Advance Report on Durable Goods", "durable", "mid"),
               ("New Residential Construction", "housing", "mid"),
               ("New Residential Sales", "housing", "mid"))
# Кто публикует: источник события в ответе (приложение называет его).
SRC = ("FED", "BLS", "BEA", "CENSUS", "DOL", "ECB", "BOJ", "BOC", "RBA", "SNB")
# Страна данных — по валюте: США, еврозона, Япония, Канада, Австралия, Швейцария.
CCS = ("USD", "EUR", "JPY", "CAD", "AUD", "CHF")
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun",
                                      "jul", "aug", "sep", "oct", "nov", "dec"), 1)}

Ev = dict[str, Any]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправление не выполняется: 3xx — это ошибка, а не новый адрес."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _tls() -> ssl.SSLContext:
    """Сертификат и имя сервера проверяются, TLS — не старше 1.2 (минимум
    задан явно, а не взят из настроек системы — как у wt_fng)."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect,
                                      urllib.request.HTTPSHandler(context=_tls()))


def _allowed(url: str) -> bool:
    """https и известный адрес — иначе в сеть не идём."""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port  # «:abc» — ValueError, а не исключение наружу
    except ValueError:
        return False
    return u.scheme in SCHEMES and u.hostname in HOSTS and not u.username and not u.password and port is None


def _log(msg: str) -> None:
    """В журнал — одной строкой, без управляющих символов и не длиннее LOG_MAX."""
    clean = "".join(c if c.isprintable() else "?" for c in msg)
    with contextlib.suppress(OSError, ValueError):
        print(f"calendar: {clean[:LOG_MAX]}", file=sys.stderr)


@dataclass
class _State:
    """Кэш модуля; меняется только под _lock."""

    hit: tuple[float, Ev] | None = None  # (monotonic, ответ)
    # Расписание каждого ведомства: (monotonic, когда спросить снова, события).
    sched: dict[str, tuple[float, list[Ev]]] = field(default_factory=dict)
    # Где держать копию расписаний (set_cache_dir); копия уже читалась.
    dir: str | None = None
    loaded: bool = False
    job: threading.Thread | None = None


_st = _State()
_lock = threading.Lock()
_busy = threading.Event()
_dl = threading.local()


def _now() -> int:
    return int(time.time())


def _fetch(url: str, limit: int) -> bytes | None:  # noqa: PLR0911 — каждый отказ — свой выход с причиной
    """GET. Любая ошибка сети, код не 200 и ответ больше limit байт — None,
    причина — в журнал. Внутри сборки — не дольше, чем осталось от бюджета."""
    if not _allowed(url):
        return None
    host = urllib.parse.urlsplit(url).hostname or ""
    dl = getattr(_dl, "at", 0.0)
    left = dl - time.monotonic() if dl else HOP
    if left <= MIN_LEFT:
        return None
    hop = min(HOP, left)
    end = time.monotonic() + hop
    ua = os.environ.get(UA_ENV, "").strip() if host in UA_HOSTS else UA
    if not ua or not ua.isprintable():
        _log(f"{host}: нет {UA_ENV} — источник просит контакт в запросе")
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
        with _opener.open(req, timeout=hop) as r:
            buf = bytearray()
            while len(buf) <= limit:
                if time.monotonic() > end:
                    _log(f"{host}: не уложился в {hop:.0f} с")
                    return None
                chunk: bytes = r.read1(min(CHUNK, limit + 1 - len(buf)))
                if not chunk:
                    return bytes(buf)
                buf += chunk
            _log(f"{host}: ответ больше {limit} байт")
            return None
    except urllib.error.HTTPError as e:
        _log(f"{host}: HTTP {e.code}")
        return None
    except (OSError, ValueError, http.client.HTTPException) as e:
        # Только тип: в тексте ошибки мог бы оказаться заголовок запроса.
        _log(f"{host}: {type(e).__name__}")
        return None


def _text(raw: bytes | None) -> str:
    return raw.decode("utf-8", "replace") if raw else ""


def _reject(_: str) -> float:
    raise ValueError("не число")


def _json(raw: bytes | None) -> object:
    """JSON без NaN и бесконечностей; битый — None."""
    if not raw:
        return None
    try:
        return json.loads(raw, parse_constant=_reject)
    except (ValueError, RecursionError):
        return None


def _local(y: int, mo: int, d: int, h: int, mi: int, tz: ZoneInfo) -> int | None:  # noqa: PLR0913 — дата и время целиком
    """Местное время города → unix, с; дата, которой нет, — None."""
    try:
        return int(datetime(y, mo, d, h, mi, tzinfo=tz).timestamp())
    except (ValueError, OverflowError):
        return None


def _macro(t: int, cc: str, m: str, imp: str, src: str, **extra: object) -> Ev:
    e: Ev = {"k": "macro", "t": t, "cc": cc, "m": m, "title": MACRO_NAMES[m], "imp": imp, "src": src}
    e.update(extra)
    return e


# ── расписания ведомств ─────────────────────────────────────────────────

def fed_decisions(page: str) -> list[int]:
    """Решения ФРС со страницы календаря: второй день заседания, 14:00 по
    Нью-Йорку. «April/May» и «30-1» — заседание через границу месяцев:
    берём последний месяц и последнее число. «22 (notation vote)» и
    «unscheduled» — не заседание по расписанию, без решения в 14:00."""
    out = []
    for blk in re.split(r'<h4><a id="\d+">', page)[1:]:
        y = blk[:4]
        if not y.isdigit():
            continue
        for m in re.finditer(r'fomc-meeting__month[^>]*>\s*<strong>([A-Za-z/]+)</strong>.*?'
                             r'fomc-meeting__date[^>]*>\s*(\d+)(?:-(\d+))?([^<]*)', blk, re.S):
            mon = MONTHS.get(m.group(1).split("/")[-1][:3].lower())
            if mon is None or re.search(r"notation|unscheduled", m.group(4), re.I):
                continue
            t = _local(int(y), mon, int(m.group(3) or m.group(2)), 14, 0, NY)
            if t is not None:
                out.append(t)
    return sorted(set(out))


def fed_fallback() -> list[int]:
    return [calendar.timegm(time.strptime(d, "%Y-%m-%d")) + h * HOUR for d, h in CAL_FOMC]


def _ics_lines(text: str) -> list[str]:
    """Строки календаря iCalendar со склеенными переносами (строка, что
    начинается с пробела, — продолжение прошлой)."""
    out: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line[:1] in (" ", "\t") and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def parse_bls(text: str) -> list[Ev]:
    """Выпуски BLS (bls.ics): время — по Нью-Йорку."""
    out = []
    summary, start = "", ""
    for line in _ics_lines(text):
        if line.startswith("BEGIN:VEVENT"):
            summary, start = "", ""
        elif line.startswith("SUMMARY:"):
            summary = html.unescape(line[8:]).strip()
        elif line.startswith("DTSTART"):
            start = line.split(":", 1)[-1].strip()
        elif line.startswith("END:VEVENT"):
            pick = BLS_PICK.get(summary)
            m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})\d{2}", start)
            if pick and m:
                y, mo, d, h, mi = (int(g) for g in m.groups())
                t = _local(y, mo, d, h, mi, NY)
                if t is not None:
                    out.append(_macro(t, "USD", pick[0], pick[1], "BLS"))
    return out


def parse_bea(data: object) -> list[Ev]:
    """Выпуски BEA (release_dates.json): время — уже UTC со сдвигом."""
    out: list[Ev] = []
    if not isinstance(data, dict):
        return out
    for name, (m, imp) in BEA_PICK.items():
        rel = data.get(name)
        dates = rel.get("release_dates") if isinstance(rel, dict) else None
        for s in dates if isinstance(dates, list) else []:
            if isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00", s):
                with contextlib.suppress(ValueError):
                    out.append(_macro(calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")),
                                      "USD", m, imp, "BEA"))
    return out


def parse_census(page: str) -> list[Ev]:
    """Выпуски Census (таблица календаря): в скрытой ячейке строки — дата и
    время по Нью-Йорку, «A202701150830»."""
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        name = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", row.split("</td>", 1)[0])).strip()
        pick = next((p for p in CENSUS_PICK if name.startswith(p[0])), None)
        m = re.search(r">\s*A(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})\s*<", row)
        if pick and m:
            y, mo, d, h, mi = (int(g) for g in m.groups())
            t = _local(y, mo, d, h, mi, NY)
            if t is not None:
                out.append(_macro(t, "USD", pick[1], pick[2], "CENSUS"))
    return out


def parse_ecb(page: str) -> list[Ev]:
    """Решения ЕЦБ: второй день заседания по денежной политике, решение —
    14:15 по Франкфурту."""
    out = []
    for d, mo, y, raw in re.findall(r"<dt>\s*(\d{2})/(\d{2})/(\d{4})\s*</dt>\s*<dd>(.*?)</dd>", page, re.S):
        what = re.sub(r"<[^>]+>", " ", raw)
        if re.search(r"monetary policy meeting", what, re.I) and re.search(r"Day 2|press conference", what, re.I) \
                and not re.search(r"non-monetary", what, re.I):
            t = _local(int(y), int(mo), int(d), 14, 15, FRANKFURT)
            if t is not None:
                out.append(_macro(t, "EUR", "rate", "high", "ECB"))
    return out


def parse_boj(page: str) -> list[Ev]:
    """Решения Банка Японии: последний день заседания из таблицы года. Час
    решения банк не назначает — событие дня (day); время — полдень по Токио
    (обычно решение тогда и выходит): так день события один и тот же почти
    во всех часовых поясах телефона."""
    out = []
    for y, table in re.findall(r"Table\s*:\s*(\d{4})(.*?)</table>", page, re.S):
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S):
            cell = html.unescape(re.sub(r"<[^>]+>", " ", row.split("</td>", 1)[0]))
            mon, day = None, None
            for m in re.finditer(r"(?:(Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)\.?\s+)?(\d{1,2})\s*\(", cell):
                if m.group(1):
                    mon = MONTHS.get(m.group(1)[:3].lower())
                day = int(m.group(2))
            if mon and day:
                t = _local(int(y), mon, day, 12, 0, TOKYO)
                if t is not None:
                    out.append(_macro(t, "JPY", "rate", "high", "BOJ", day=True))
    return out


def parse_boc(page: str) -> list[Ev]:
    """Решения Банка Канады: «Interest Rate Announcement» среди ближайших
    событий банка — день и час (по Торонто) с той же страницы."""
    out = []
    for art in page.split("<article")[1:]:
        d = re.search(r"media-date[^>]*>\s*([A-Z][a-z]+) (\d{1,2}), (\d{4})\s*<", art)
        h = re.search(r"media-heading.*?<a[^>]*>([^<]*)</a>", art, re.S)
        tm = re.search(r"<p>\s*(\d{2}):(\d{2}) \(ET\)", art)
        if not (d and h and tm and h.group(1).strip().startswith("Interest Rate Announcement")):
            continue
        mon = MONTHS.get(d.group(1)[:3].lower())
        t = _local(int(d.group(3)), mon, int(d.group(2)), int(tm.group(1)), int(tm.group(2)), TORONTO) if mon else None
        if t is not None:
            out.append(_macro(t, "CAD", "rate", "mid", "BOC"))
    return out


def parse_rba(page: str) -> list[Ev]:
    """Решения Резервного банка Австралии: последний день заседания из
    таблицы года (столбец Monetary Policy Board); решение — в 14:30 по
    Сиднею во второй день (так пишет сам РБА)."""
    out = []
    for y, table in re.findall(r"Board meeting schedule (\d{4})\s*</caption>(.*?)</table>", page, re.S):
        for row in re.findall(r'<th scope="row">[^<]*</th>\s*<td>(.*?)</td>', table, re.S):
            last = re.findall(r"(\d{1,2})\s+([A-Za-z]+)", html.unescape(re.sub(r"<[^>]+>", " ", row)))
            mon = MONTHS.get(last[-1][1][:3].lower()) if last else None
            t = _local(int(y), mon, int(last[-1][0]), 14, 30, SYDNEY) if mon else None
            if t is not None:
                out.append(_macro(t, "AUD", "rate", "mid", "RBA"))
    return out


def parse_snb(page: str) -> list[Ev]:
    """Решения Швейцарского национального банка: «Monetary policy assessment
    … (press release)» в расписании банка — день и час (по Цюриху)."""
    out = []
    for item in page.split("<li")[1:]:
        d = re.search(r"publication-date[^>]*>\s*(\d{2})\.(\d{2})\.(\d{4})\s*<", item)
        tm = re.search(r"publication-type[^>]*>\s*(\d{2}):(\d{2})\s*<", item)
        if d and tm and re.search(r"<h3[^>]*>\s*Monetary policy assessment of [^<]*\(press release\)\s*</h3>", item):
            t = _local(int(d.group(3)), int(d.group(2)), int(d.group(1)), int(tm.group(1)), int(tm.group(2)), ZURICH)
            if t is not None:
                out.append(_macro(t, "CHF", "rate", "mid", "SNB"))
    return out


def _holidays(y: int) -> set[tuple[int, int]]:
    """Федеральные праздники США, что могут выпасть на четверг: даты
    (1 января, 19 июня, 4 июля, 11 ноября, 25 декабря) и День благодарения."""
    d = calendar.timegm((y, 11, 1, 0, 0, 0))
    while time.gmtime(d).tm_wday != 3:
        d += DAY
    thanks = time.gmtime(d + 3 * 7 * DAY)
    return {(1, 1), (6, 19), (7, 4), (11, 11), (12, 25), (thanks.tm_mon, thanks.tm_mday)}


def claims(lo: int, hi: int) -> list[Ev]:
    """Заявки на пособие по безработице (Минтруд США): каждый четверг в 8:30
    по Нью-Йорку; четверг — праздник — в среду."""
    out = []
    d = lo // DAY * DAY
    while time.gmtime(d).tm_wday != 3:
        d += DAY
    while d <= hi:
        g = time.gmtime(d)
        if (g.tm_mon, g.tm_mday) in _holidays(g.tm_year):
            g = time.gmtime(d - DAY)
        t = _local(g.tm_year, g.tm_mon, g.tm_mday, 8, 30, NY)
        if t is not None and lo <= t <= hi:
            out.append(_macro(t, "USD", "claims", "mid", "DOL"))
        d += 7 * DAY
    return out


def minutes(decisions: list[int]) -> list[Ev]:
    """Протоколы ФРС: через три недели после решения, в тот же час по
    Нью-Йорку (14:00; переход на летнее время между ними учтён)."""
    return [_macro(int((datetime.fromtimestamp(t, NY) + timedelta(days=21)).timestamp()), "USD", "minutes", "high", "FED")
            for t in decisions]


# Источник → (адрес, предел, разбор). Решения ФРС — отдельно (fomc).
SOURCES: dict[str, tuple[str, int, Callable[[bytes], list[Ev]]]] = {
    "bls": (BLS_URL, PAGE_MAX, lambda raw: parse_bls(_text(raw))),
    "bea": (BEA_URL, PAGE_MAX, lambda raw: parse_bea(_json(raw))),
    "census": (CENSUS_URL, PAGE_MAX, lambda raw: parse_census(_text(raw))),
    "ecb": (ECB_URL, PAGE_MAX, lambda raw: parse_ecb(_text(raw))),
    "boj": (BOJ_URL, PAGE_MAX, lambda raw: parse_boj(_text(raw))),
    "boc": (BOC_URL, PAGE_MAX, lambda raw: parse_boc(_text(raw))),
    "rba": (RBA_URL, PAGE_MAX, lambda raw: parse_rba(_text(raw))),
    "snb": (SNB_URL, PAGE_MAX, lambda raw: parse_snb(_text(raw))),
    "fed": (FED_URL, PAGE_MAX, lambda raw: [{"k": "fomc", "t": t, "imp": "high"} for t in fed_decisions(_text(raw))]),
}
# Меньше этого событий — страница не та (переделали сайт), прошлое лучше.
SOURCE_MIN = {"bls": 4, "bea": 3, "census": 4, "ecb": 2, "boj": 2, "boc": 2, "rba": 4, "snb": 2, "fed": 4}
SAVED = "calendar_sched.json"


def _ev_ok(e: object) -> bool:
    """Событие расписания из копии с диска — того вида, что пишет модуль."""
    if not isinstance(e, dict) or type(e.get("t")) is not int or not T_MIN <= e["t"] <= T_MAX:
        return False
    if e.get("k") == "fomc":
        return set(e) == {"k", "t", "imp"} and e["imp"] == "high"
    return (e.get("k") == "macro" and e.get("m") in MACRO_NAMES and e.get("title") == MACRO_NAMES[e["m"]]
            and e.get("cc") in CCS and e.get("imp") in ("high", "mid")
            and e.get("src") in SRC and set(e) <= {"k", "t", "cc", "m", "title", "imp", "src", "day"}
            and e.get("day", True) is True)


def _load() -> None:
    """Копия расписаний с диска — один раз после запуска: сайт ведомства
    молчит, а лента не пустеет."""
    with _lock:
        if _st.loaded or not _st.dir:
            _st.loaded = True
            return
        _st.loaded = True
        path = os.path.join(_st.dir, SAVED)
    try:
        with open(path, "rb") as f:
            got = _json(f.read(PAGE_MAX + 1))
    except OSError:
        return
    if not isinstance(got, dict):
        return
    with _lock:
        for name in SOURCES:
            evs = got.get(name)
            if name not in _st.sched and isinstance(evs, list) and evs and all(_ev_ok(e) for e in evs):
                # Спросить ведомство — сразу: копия могла устареть.
                _st.sched[name] = (float("-inf"), list(evs))


def _save() -> None:
    with _lock:
        if not _st.dir:
            return
        body = json.dumps({k: v[1] for k, v in _st.sched.items()}, separators=(",", ":"))
        path = os.path.join(_st.dir, SAVED)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body)
        os.replace(tmp, path)
    except OSError as e:
        _log(f"копия расписаний: {type(e).__name__}")
        with contextlib.suppress(OSError):
            os.remove(tmp)


def _schedules() -> dict[str, list[Ev]]:
    """Расписания ведомств: устаревшее — перечитать; не ответило — прошлое."""
    _load()
    mono = time.monotonic()
    changed = False
    for name, (url, limit, parse) in SOURCES.items():
        with _lock:
            due, _old = _st.sched.get(name, (float("-inf"), []))
        if mono < due:
            continue
        evs = parse(_fetch(url, limit) or b"")
        with _lock:
            if len(evs) >= SOURCE_MIN[name]:
                _st.sched[name] = (mono + SCHED_TTL, evs)
                changed = True
            else:
                _log(f"{name}: расписания нет ({len(evs)} событий) — прошлое, снова через {RETRY / 60:.0f} мин")
                _st.sched[name] = (mono + RETRY, _st.sched.get(name, (0.0, []))[1])
    if changed:
        _save()
    with _lock:
        return {k: list(v[1]) for k, v in _st.sched.items()}


# ── сборка ─────────────────────────────────────────────────────────────

def build() -> Ev:
    """Вся лента: неделя назад и полтора месяца вперёд, по времени."""
    now = _now()
    lo = now // DAY * DAY - PAST_DAYS * DAY
    hi = now + DAYS * DAY
    _dl.at = time.monotonic() + BUDGET
    try:
        sched = _schedules()
    finally:
        _dl.at = 0.0
    fomc = [e["t"] for e in sched.get("fed") or []] or fed_fallback()
    ev: list[Ev] = [{"k": "fomc", "t": t, "imp": "high"} for t in fomc]
    for name in SOURCES:
        if name != "fed":
            ev += sched.get(name) or []
    ev += minutes(fomc) + claims(lo, hi)
    # Дубли одного выпуска (у BEA бывают) — одно событие.
    seen: set[tuple[object, ...]] = set()
    items = []
    for e in sorted(ev, key=lambda x: (x["t"], x["k"], str(x.get("m") or ""))):
        key = (e["k"], e["t"], e.get("m"), e.get("cc"))
        if key in seen or not lo <= e["t"] <= hi:
            continue
        seen.add(key)
        items.append(e)
    return {"ok": True, "at": now, "items": items}


def _run() -> None:
    try:
        r = build()
    except Exception as e:  # noqa: BLE001 — сбой сборки не роняет сервер: остаётся прошлый ответ
        _log(f"сборка: {type(e).__name__}: {e}")
        r = None
    with _lock:
        if r is not None:
            _st.hit = (time.monotonic(), r)
        _st.job = None
    _busy.clear()


def data(wait: float = BUDGET + 5) -> Ev:
    """Ответ /api/calendar. Свежий — из кэша; устаревший — сразу, а новый
    собирается в фоне одним потоком; первого ещё нет — ждём его не дольше wait."""
    with _lock:
        hit = _st.hit
        fresh = hit is not None and time.monotonic() - hit[0] < TTL
        job = _st.job
        if not fresh and job is None and not _busy.is_set():
            _busy.set()
            job = threading.Thread(target=_run, name="calendar", daemon=True)
            _st.job = job
            job.start()
    if hit is None and job is not None:
        job.join(wait)
        with _lock:
            hit = _st.hit
    return hit[1] if hit else {"ok": False, "error": "no_data"}


def set_cache_dir(path: str | None) -> None:
    """Где держать копию расписаний (None — нигде)."""
    with _lock:
        _st.dir = path
        _st.loaded = False
