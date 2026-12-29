"""Календарь событий, которые двигают рынок, — отдельный модуль API (/api/calendar).

Одна лента по дням:
  macro — расписания самих ведомств: США — BLS (занятость, инфляция CPI и
          PPI, вакансии JOLTS), BEA (ВВП, расходы и инфляция PCE, торговый
          баланс), Census (розничные продажи, заказы товаров длительного
          пользования, жильё), заявки на пособие (Минтруд США, по его
          правилу: четверг 8:30 по Нью-Йорку, в праздник — среда) и протоколы
          ФРС (по её правилу: через три недели после решения, 14:00);
          решения ЕЦБ, Банка Англии и Банка Японии — с их сайтов;
  fomc  — решения ФРС с её сайта (запасной список — CAL_FOMC);
  list  — листинги и делистинги OKX и Bybit, из их открытых API объявлений;
  cme   — экспирация фьючерсов CME на BTC: последняя пятница месяца;
  opt   — экспирации опционов BTC и ETH: номинал, Max Pain, Put/Call — из
          модуля опционов сервера (set_options);
  unl   — разлоки токенов из своего календаря разлоков сервера (set_unlocks).
Прошедшая неделя тоже в ответе — приложение показывает её по кнопке.

Права (проверено 29.12.2026, README «Календарь»):
  - ФРС, BLS, BEA, Census, Минтруд США — сайты правительства США,
    общественное достояние;
  - ЕЦБ: информацию сайта можно свободно использовать, точно и со ссылкой
    на ЕЦБ; Банк Англии и Банк Японии — сайты для некоммерческого
    использования, поэтому от них берём только даты заседаний (факты) и
    называем источник;
  - объявления OKX и Bybit — только заголовок, время и ссылка на саму
    биржу; Binance убран (внутренний адрес сайта и обход блокировки по
    стране, который Binance прямо запрещает). Обход блокировок здесь не
    используется: биржа закрыта для страны сервера — её листингов нет;
  - ForexFactory (их база календаря защищена, распространять её запрещено)
    и Nasdaq (только личное некоммерческое использование) убраны совсем —
    вместе с прогнозами аналитиков и отчётами компаний (решение владельца
    29.12.2026).

Сеть — как у wt_fng: только https и только к HOSTS, без перенаправлений и
прокси из окружения, TLS не ниже 1.2, ответ ограничен по размеру и по
времени целиком; разбор — без NaN, бесконечностей и сверхглубокой
вложенности; в журнал — без управляющих символов. Текст источников наружу
уходит только у листингов (заголовок объявления — проверенный, короткий,
без управляющих символов); у макро-событий название — наше (MACRO_NAMES).
Снаружи модуль ничего не принимает: у /api/calendar нет параметров. Какой
код в модуле допустим, проверяет tests/test_calendar_policy.py.

Модуль ни от чего в whale_api не зависит: сеть — через _fetch (тесты
подменяют только её), часы — через _now; опционы и разлоки — через
set_options и set_unlocks.
"""
from __future__ import annotations

import calendar
import contextlib
import html
import http.client
import json
import math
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
# Листинги — свежие объявления за неделю.
LIST_DAYS = 7
# Порог экспираций опционов и разлоков, $.
OPT_MIN = {"BTC": 300_000_000.0, "ETH": 100_000_000.0}
UNL_MIN = 10_000_000.0
# Бюджет одной сборки и предел на один запрос, с.
BUDGET = 40.0
HOP = 20.0
MIN_LEFT = 0.2
LOG_MAX = 300
CHUNK = 65_536
# Предел ответа источника, байт (страницы ведомств — 40–170 КБ).
PAGE_MAX = 2 << 20
LIST_MAX = 1 << 20
# Заголовок объявления биржи — не длиннее, символов.
TITLE_MAX = 140
# Сколько объявлений с одной ленты.
FEED_MAX = 50
# Правдоподобные границы: время события, номинал, цена.
T_MIN, T_MAX = 1_600_000_000, 2_200_000_000
USD_MAX = 1e13
PX_MAX = 1e8

NY = ZoneInfo("America/New_York")
LONDON = ZoneInfo("Europe/London")
FRANKFURT = ZoneInfo("Europe/Berlin")
TOKYO = ZoneInfo("Asia/Tokyo")

FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
BLS_URL = "https://www.bls.gov/schedule/news_release/bls.ics"
BEA_URL = "https://apps.bea.gov/API/signup/release_dates.json"
CENSUS_URL = "https://www.census.gov/economic-indicators/calendar-listview.html"
ECB_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
BOE_URL = "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates"
BOJ_URL = "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm"
OKX_URL = "https://www.okx.com/api/v5/support/announcements?annType="
BYBIT_URL = "https://api.bybit.com/v5/announcements/index?locale=en-US&limit=20&type="

HOSTS = frozenset({"www.federalreserve.gov", "www.bls.gov", "apps.bea.gov", "www.census.gov",
                   "www.ecb.europa.eu", "www.bankofengland.co.uk", "www.boj.or.jp",
                   "www.okx.com", "api.bybit.com"})
# Куда может вести ссылка объявления: только на саму биржу.
LINK_HOSTS = frozenset({"www.okx.com", "okx.com", "announcements.bybit.com", "www.bybit.com", "bybit.com"})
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
SRC = ("FED", "BLS", "BEA", "CENSUS", "DOL", "ECB", "BOE", "BOJ")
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
    # Последний удачный ответ каждой ленты объявлений.
    feeds: dict[str, list[Ev]] = field(default_factory=dict)
    # Откуда брать опционы и разлоки (set_options, set_unlocks).
    options: Callable[[str], object] | None = None
    unlocks: Callable[[], object] | None = None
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


def parse_boe(page: str) -> list[Ev]:
    """Решения Банка Англии: даты под «ГГГГ confirmed dates» и «ГГГГ
    provisional dates» (предварительные — tent), 12:00 по Лондону."""
    out = []
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    parts = re.split(r"(\d{4}) (confirmed|provisional) dates", text)
    for i in range(1, len(parts) - 2, 3):
        y, kind, body = int(parts[i]), parts[i + 1], parts[i + 2]
        for d, mon in re.findall(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday)\s+(\d{1,2})\s+([A-Z][a-z]+)", body):
            mo = MONTHS.get(mon[:3].lower())
            t = _local(y, mo, int(d), 12, 0, LONDON) if mo else None
            if t is not None:
                out.append(_macro(t, "GBP", "rate", "high", "BOE", **({"tent": True} if kind == "provisional" else {})))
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


def good_friday(y: int) -> tuple[int, int]:
    """Страстная пятница года (месяц, день): за два дня до католической Пасхи
    (вычисление Пасхи — по анонимному григорианскому алгоритму)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l7 = (2 * e + 2 * i - h - k + 32) % 7
    m = (a + 11 * h + 19 * l7) // 433
    month = (h + l7 - 7 * m + 90) // 25
    day = (h + l7 - 7 * m + 33 * month + 19) % 32
    t = time.gmtime(calendar.timegm((y, month, day, 0, 0, 0)) - 2 * DAY)
    return t.tm_mon, t.tm_mday


def cme(lo: int, hi: int) -> list[Ev]:
    """Экспирация фьючерсов CME на BTC — последняя пятница месяца, 16:00 по
    Лондону; пятница — не рабочий день биржи (Рождество, Страстная пятница) —
    рабочий день перед ней (правила контракта CME: 25.12.2026 — пятница,
    экспирация 24-го; 26.03.2027 — Страстная пятница, экспирация 25-го)."""
    out = []
    y, m = time.gmtime(lo).tm_year, time.gmtime(lo).tm_mon
    for _ in range(3):
        nxt = calendar.timegm((y + (m == 12), m % 12 + 1, 1, 0, 0, 0))
        d = nxt - DAY
        while time.gmtime(d).tm_wday != 4:
            d -= DAY
        g = time.gmtime(d)
        if (g.tm_mon, g.tm_mday) in ((12, 25), good_friday(g.tm_year)):
            g = time.gmtime(d - DAY)
        t = _local(g.tm_year, g.tm_mon, g.tm_mday, 16, 0, LONDON)
        if t is not None and lo <= t <= hi:
            out.append({"k": "cme", "t": t, "imp": "mid"})
        y, m = y + (m == 12), m % 12 + 1
    return out


# Источник → (адрес, предел, разбор). Решения ФРС — отдельно (fomc).
SOURCES: dict[str, tuple[str, int, Callable[[bytes], list[Ev]]]] = {
    "bls": (BLS_URL, PAGE_MAX, lambda raw: parse_bls(_text(raw))),
    "bea": (BEA_URL, PAGE_MAX, lambda raw: parse_bea(_json(raw))),
    "census": (CENSUS_URL, PAGE_MAX, lambda raw: parse_census(_text(raw))),
    "ecb": (ECB_URL, PAGE_MAX, lambda raw: parse_ecb(_text(raw))),
    "boe": (BOE_URL, PAGE_MAX, lambda raw: parse_boe(_text(raw))),
    "boj": (BOJ_URL, PAGE_MAX, lambda raw: parse_boj(_text(raw))),
    "fed": (FED_URL, PAGE_MAX, lambda raw: [{"k": "fomc", "t": t, "imp": "high"} for t in fed_decisions(_text(raw))]),
}
# Меньше этого событий — страница не та (переделали сайт), прошлое лучше.
SOURCE_MIN = {"bls": 4, "bea": 3, "census": 4, "ecb": 2, "boe": 2, "boj": 2, "fed": 4}
SAVED = "calendar_sched.json"


def _ev_ok(e: object) -> bool:
    """Событие расписания из копии с диска — того вида, что пишет модуль."""
    if not isinstance(e, dict) or type(e.get("t")) is not int or not T_MIN <= e["t"] <= T_MAX:
        return False
    if e.get("k") == "fomc":
        return set(e) == {"k", "t", "imp"} and e["imp"] == "high"
    return (e.get("k") == "macro" and e.get("m") in MACRO_NAMES and e.get("title") == MACRO_NAMES[e["m"]]
            and e.get("cc") in ("USD", "EUR", "GBP", "JPY") and e.get("imp") in ("high", "mid")
            and e.get("src") in SRC and set(e) <= {"k", "t", "cc", "m", "title", "imp", "src", "tent", "day"}
            and all(e[k] is True for k in ("tent", "day") if k in e))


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


# ── листинги бирж ───────────────────────────────────────────────────────

def _link(url: object) -> str:
    """Ссылка объявления — только https на саму биржу; иначе без ссылки."""
    if not isinstance(url, str) or len(url) > 400 or not url.isprintable():
        return ""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        return ""
    return url if u.scheme == "https" and u.hostname in LINK_HOSTS and not u.username and port is None else ""


def _title(s: object) -> str:
    if not isinstance(s, str):
        return ""
    s = re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in html.unescape(s))).strip()
    return s[:TITLE_MAX]


def _ms(v: object) -> int:
    """Время объявления (мс, числом или строкой) → с; не то — 0."""
    if isinstance(v, str) and re.fullmatch(r"\d{10,14}", v):
        v = int(v)
    if type(v) is not int:
        return 0
    t = v // 1000
    return t if T_MIN <= t <= T_MAX else 0


def parse_okx(data: object, delist: bool) -> list[Ev] | None:
    """Объявления OKX; не тот ответ — None (тогда — прошлый удачный)."""
    if not isinstance(data, dict) or str(data.get("code")) != "0" or not isinstance(data.get("data"), list):
        return None
    out = []
    for blk in data["data"]:
        for a in (blk.get("details") if isinstance(blk, dict) else None) or []:
            if isinstance(a, dict):
                out.append(("OKX", _title(a.get("title")), _ms(a.get("pTime")), _link(a.get("url")), delist))
    return [_list_ev(*a) for a in out[:FEED_MAX] if a[1] and a[2]]


def parse_bybit(data: object, delist: bool) -> list[Ev] | None:
    """Объявления Bybit; не тот ответ — None."""
    if not isinstance(data, dict) or data.get("retCode") != 0 or not isinstance(data.get("result"), dict):
        return None
    rows = data["result"].get("list")
    out = []
    for a in rows if isinstance(rows, list) else []:
        if isinstance(a, dict):
            t = _ms(a.get("publishTime")) or _ms(a.get("dateTimestamp"))
            out.append(("Bybit", _title(a.get("title")), t, _link(a.get("url")), delist))
    return [_list_ev(*a) for a in out[:FEED_MAX] if a[1] and a[2]]


def _list_ev(ex: str, title: str, t: int, url: str, delist: bool) -> Ev:
    e: Ev = {"k": "list", "t": t, "ex": ex, "title": title, "de": delist, "imp": "mid"}
    if url:
        e["url"] = url
    return e


FEEDS: tuple[tuple[str, str, bool, Callable[[object, bool], list[Ev] | None]], ...] = (
    ("okx-new", OKX_URL + "announcements-new-listings", False, parse_okx),
    ("okx-del", OKX_URL + "announcements-delistings", True, parse_okx),
    ("bybit-new", BYBIT_URL + "new_crypto", False, parse_bybit),
    ("bybit-del", BYBIT_URL + "delistings", True, parse_bybit),
)


def _listings(lo: int) -> list[Ev]:
    """Каждая лента — отдельно: не ответила одна — её прошлый удачный ответ."""
    out = []
    for key, url, delist, parse in FEEDS:
        got = parse(_json(_fetch(url, LIST_MAX)), delist)
        with _lock:
            if got is not None:
                _st.feeds[key] = got
            else:
                _log(f"{key}: лента объявлений не пришла — прошлая")
            out += [e for e in _st.feeds.get(key) or [] if e["t"] >= lo]
    return out


# ── опционы и разлоки (данные сервера) ──────────────────────────────────

def _num(v: object, hi: float) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) \
        and 0 <= v <= hi else None


def _options(lo: int, hi: int) -> list[Ev]:
    """Экспирации BTC и ETH от модуля опционов: номинал от порога, Max Pain,
    Put/Call. Не тот ответ — без экспираций, а не мусор."""
    out = []
    src = _st.options
    for sym, floor in OPT_MIN.items():
        try:
            r = src(sym) if src else None
        except Exception as err:  # noqa: BLE001 — сбой опционов не роняет календарь
            _log(f"опционы {sym}: {type(err).__name__}")
            continue
        if not isinstance(r, dict) or r.get("ok") is not True or not isinstance(r.get("exp"), list):
            continue
        px = _num(r.get("px"), PX_MAX)
        if not px:
            continue
        for e in r["exp"]:
            if not isinstance(e, dict):
                continue
            ts, c, p, mp = e.get("ts"), _num(e.get("c"), USD_MAX), _num(e.get("p"), USD_MAX), _num(e.get("mp"), PX_MAX)
            if type(ts) is not int or c is None or p is None or mp is None or not lo <= ts <= hi:
                continue
            n = (c + p) * px
            if n < floor or n > USD_MAX:
                continue
            out.append({"k": "opt", "t": ts, "sym": sym, "n": round(n), "mp": mp,
                        "pcr": round(p / c, 2) if c else None, "px": px, "imp": "high" if n >= 1e9 else "mid"})
    return out


def _unlocks(lo: int, hi: int) -> list[Ev]:
    """Разлоки от $10M из календаря разлоков сервера."""
    src = _st.unlocks
    try:
        u = src() if src else None
    except Exception as err:  # noqa: BLE001 — сбой разлоков не роняет календарь
        _log(f"разлоки: {type(err).__name__}")
        return []
    items = u.get("items") if isinstance(u, dict) else None
    out = []
    for e in items if isinstance(items, list) else []:
        if not isinstance(e, dict):
            continue
        ts, usd, sym = e.get("ts"), _num(e.get("usd"), USD_MAX), e.get("sym")
        if type(ts) is not int or usd is None or not isinstance(sym, str) or not re.fullmatch(r"[A-Z0-9]{1,15}", sym):
            continue
        if not lo <= ts <= hi or usd < UNL_MIN:
            continue
        pct = _num(e.get("pct"), 100.0)
        name = _title(e.get("name"))[:40] or sym
        kind = e.get("kind") if isinstance(e.get("kind"), str) and re.fullmatch(r"[a-z]{1,12}", e["kind"]) else None
        out.append({"k": "unl", "t": ts, "sym": sym, "name": name, "usd": round(usd), "pct": pct, "kind": kind,
                    "imp": "high" if (pct or 0) >= 2 or usd >= 50e6 else "mid"})
    return out


# ── сборка ─────────────────────────────────────────────────────────────

def build() -> Ev:
    """Вся лента: неделя назад и полтора месяца вперёд, по времени."""
    now = _now()
    lo = now // DAY * DAY - PAST_DAYS * DAY
    hi = now + DAYS * DAY
    _dl.at = time.monotonic() + BUDGET
    try:
        sched = _schedules()
        listings = _listings(now - LIST_DAYS * DAY)
    finally:
        _dl.at = 0.0
    fomc = [e["t"] for e in sched.get("fed") or []] or fed_fallback()
    ev: list[Ev] = [{"k": "fomc", "t": t, "imp": "high"} for t in fomc]
    for name in SOURCES:
        if name != "fed":
            ev += sched.get(name) or []
    ev += minutes(fomc) + claims(lo, hi) + cme(lo, hi) + listings + _options(lo, hi) + _unlocks(lo, hi)
    # Торговый баланс выпускают BEA и Census вместе — одно событие.
    seen: set[tuple[object, ...]] = set()
    items = []
    for e in sorted(ev, key=lambda x: (x["t"], x["k"], str(x.get("m") or x.get("sym") or x.get("title") or ""))):
        key = (e["k"], e["t"], e.get("m"), e.get("cc"), e.get("sym"), e.get("title") if e["k"] == "list" else None)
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


def set_options(fn: Callable[[str], object] | None) -> None:
    """Откуда брать ответ опционов монеты (как /api/options)."""
    with _lock:
        _st.options = fn


def set_unlocks(fn: Callable[[], object] | None) -> None:
    """Откуда брать календарь разлоков (как /api/unlocks)."""
    with _lock:
        _st.unlocks = fn
