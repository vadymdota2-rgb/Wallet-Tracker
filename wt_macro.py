"""Макро-глобус — отдельный модуль API (/api/macro).

Бесплатный (решение владельца 29.12.2026: Премиум на него не
распространяется). Для каждой страны — шесть показателей ОЭСР и их тренд
за последний период, и по ним цвет страны на глобусе:
  cpi — инфляция, г/г, %: снижается — хорошо;
  une — безработица, %: снижается — хорошо;
  gdp — рост ВВП, г/г, %: ускоряется — хорошо;
  cli — опережающий индикатор ОЭСР: растёт — хорошо;
  bci — доверие бизнеса: растёт — хорошо;
  cci — доверие потребителей: растёт — хорошо.
Тренд — последнее значение против значения на три месяца раньше (у
квартальных рядов — квартал назад); изменение меньше EPS — «без изменений»
(половина улучшения). Цвет (правило владельца 29.12.2026: зелёный — всё
улучшается, красный — всё ухудшается, жёлтый — поровну; 30.12.2026 —
голосуют четыре блока, а не шесть показателей, PILLARS): доля улучшения не
меньше 2/3 — «g» (зелёный), не больше 1/3 — «r» (красный), между — «y»
(жёлтый); меньше MIN_PILLARS блоков с трендом — «n» (данных мало, серый).

Фаза делового цикла (ph) — по методике ОЭСР («часы делового цикла»):
опережающий индикатор выше нормы (100) и растёт — «up» (подъём), выше и
падает — «slow» (замедление), ниже и падает — «down» (спад), ниже и растёт —
«rec» (восстановление). Нет индикатора или он не сдвинулся — фазы нет.

Показатель считается, только если он свежий: месячный — не старше
FRESH_M месяцев, квартальный — не старше FRESH_Q месяцев от конца квартала.
Приложение не показывает того, чего не знает: старый ряд (у ОЭСР, например,
инфляция части стран Европы обрывается на декабре 2025) — показателя нет.

Права (проверено 29.12.2026, README «Макро-глобус»): данные ОЭСР —
свободное использование, в том числе коммерческое, с указанием источника
(с 1 июля 2024 года — CC BY 4.0); источник назван на экране и в «Условиях».
Логотипа ОЭСР нет, одобрения ОЭСР не заявляем.

Сеть — как у wt_calendar: только https и только к HOSTS, без
перенаправлений и прокси из окружения, TLS не ниже 1.2, ответ ограничен по
размеру и по времени целиком; разбор — только известные страны и
показатели, числа — конечные и правдоподобные; в журнал — без управляющих
символов. Снаружи модуль ничего не принимает: у /api/macro нет параметров.
Какой код в модуле допустим, проверяет tests/test_macro_policy.py.

Модуль ни от чего в whale_api не зависит: сеть — через _fetch (тесты
подменяют только её), часы — через _now.
"""
from __future__ import annotations

import contextlib
import csv
import http.client
import io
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
from fractions import Fraction
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover — только для mypy, при запуске не выполняется
    from collections.abc import Callable

# Ответ живёт в кэше столько, с; ряды ОЭСР перечитываются раз в SRC_TTL, не
# ответила ОЭСР — снова через RETRY, а пока — прошлые ряды.
TTL = 1800.0
SRC_TTL = 12 * 3600.0
RETRY = 1800.0
# Бюджет одной сборки и предел на один запрос, с (ОЭСР отвечает за 1–3 с).
BUDGET = 60.0
HOP = 30.0
MIN_LEFT = 0.2
LOG_MAX = 300
CHUNK = 65_536
# Предел ответа, байт (наборы — 30–170 КБ).
PAGE_MAX = 4 << 20
# Сколько месяцев истории просить: тренд за три месяца, запас на пропуски.
HISTORY_M = 15
# Свежесть: месяцев от последнего наблюдения до текущего месяца.
FRESH_M = 5
FRESH_Q = 9
# Тренд: предыдущее значение — не ближе LAG и не дальше LAG_MAX месяцев.
LAG = 3
LAG_MAX = 6
# Меньше этого изменение — «без изменений» (п. п. у процентов, пункты у индексов).
EPS = 0.1
# Правило владельца 30.12.2026 («делай как считаем нужным»): голосуют четыре
# блока, внутри блока показатели — поровну. Опросы (доверие бизнеса и
# потребителей) — один блок: опережающий индикатор ОЭСР их уже включает, и
# шестью равными голосами настроения весили почти половину.
PILLARS: dict[str, tuple[str, ...]] = {
    "growth": ("gdp", "cli"), "labor": ("une",), "prices": ("cpi",), "mood": ("bci", "cci"),
}
# Меньше этого блоков с трендом — цвета нет.
MIN_PILLARS = 3
# Норма опережающего индикатора ОЭСР (долгосрочный тренд = 100).
CLI_NORM = 100.0

BASE = "https://sdmx.oecd.org/public/rest/data/"
# Опережающий индикатор, доверие бизнеса и потребителей (один набор).
STES_URL = BASE + "OECD.SDD.STES,DSD_STES@DF_CLI,/.M.LI+BCICP+CCICP.IX._Z.AA.IX._Z.H"
# Инфляция, г/г: месячная и квартальная (у Австралии и Новой Зеландии — только квартальная).
CPI_URL = BASE + "OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,/.M+Q.N.CPI.PA._T.N.GY"
UNE_URL = BASE + "OECD.SDD.TPS,DSD_LFS@DF_IALFS_UNE_M,/.UNE_LF_M.PT_LF_SUB._Z.Y._T.Y_GE15._Z.M"
GDP_URL = BASE + "OECD.SDD.NAD,DSD_NAMAIN1@DF_QNA_EXPENDITURE_GROWTH_OECD,/Q.Y..S1.S1.B1GQ._Z._Z._Z.PC.L.GY.T0102"

HOSTS = frozenset({"sdmx.oecd.org"})
SCHEMES = frozenset({"https"})
UA = "wallet-tracker/1.0"

# Страны глобуса (ISO 3166-1 alpha-3) — члены ОЭСР и крупные страны, по
# которым у ОЭСР есть ряды; агрегаты (OECD, G20, EA20…) не берутся.
COUNTRIES = frozenset({
    "USA", "CAN", "MEX", "BRA", "ARG", "CHL", "COL", "CRI", "GBR", "IRL", "FRA", "DEU", "ITA", "ESP", "PRT", "NLD",
    "BEL", "LUX", "CHE", "AUT", "DNK", "NOR", "SWE", "FIN", "ISL", "POL", "CZE", "SVK", "HUN", "SVN", "HRV", "ROU",
    "BGR", "GRC", "TUR", "EST", "LVA", "LTU", "ISR", "SAU", "ZAF", "IND", "CHN", "JPN", "KOR", "IDN", "AUS", "NZL",
})
# Показатель → хорошо, когда он снижается (-1) или растёт (+1); правдоподобные пределы.
IND: dict[str, tuple[int, float, float]] = {
    "cpi": (-1, -50.0, 1000.0), "une": (-1, 0.0, 60.0), "gdp": (1, -50.0, 50.0),
    "cli": (1, 50.0, 150.0), "bci": (1, 50.0, 150.0), "cci": (1, 50.0, 150.0),
}
STES_MEASURE = {"LI": "cli", "BCICP": "bci", "CCICP": "cci"}
PERIOD = re.compile(r"(\d{4})-(?:(0[1-9]|1[0-2])|Q([1-4]))")
SAVED = "macro_src.json"

Ev = dict[str, Any]
# Ряд: (страна, показатель, частота «M»/«Q») → {месяц: значение}; месяц —
# год × 12 + номер месяца − 1 (у квартала — последний месяц квартала).
Series = dict[tuple[str, str, str], dict[int, float]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправление не выполняется: 3xx — это ошибка, а не новый адрес."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _tls() -> ssl.SSLContext:
    """Сертификат и имя сервера проверяются, TLS — не старше 1.2 (минимум
    задан явно, а не взят из настроек системы)."""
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
        print(f"macro: {clean[:LOG_MAX]}", file=sys.stderr)


@dataclass
class _State:
    """Кэш модуля; меняется только под _lock."""

    hit: tuple[float, Ev] | None = None  # (monotonic, ответ)
    # Ряды каждого набора: (monotonic, когда спросить снова, ряды).
    src: dict[str, tuple[float, Series]] = field(default_factory=dict)
    # Где держать копию рядов (set_cache_dir); копия уже читалась.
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
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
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


def month_of(period: str) -> tuple[int, str] | None:
    """«2026-11» → (месяц, «M»), «2026-Q3» → (последний месяц квартала, «Q»);
    иначе None."""
    m = PERIOD.fullmatch(period)
    if not m:
        return None
    y = int(m.group(1))
    if m.group(2):
        return y * 12 + int(m.group(2)) - 1, "M"
    return y * 12 + int(m.group(3)) * 3 - 1, "Q"


def period_of(month: int, freq: str) -> str:
    """Обратно: месяц → «2026-11» или «2026-Q3»."""
    y, m = divmod(month, 12)
    return f"{y}-Q{m // 3 + 1}" if freq == "Q" else f"{y}-{m + 1:02d}"


def parse_csv(raw: bytes | None, pick: Callable[[dict[str, str]], str | None]) -> Series:
    """CSV ОЭСР → ряды. pick(строка) — какой это показатель (None — мимо).
    Строка не того вида (страна не из COUNTRIES, период, число вне пределов
    показателя) отбрасывается целиком."""
    out: Series = {}
    if not raw:
        return out
    try:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    except (UnicodeDecodeError, csv.Error):
        return out
    for r in rows:
        area, ind = r.get("REF_AREA"), pick(r)
        when = month_of(r.get("TIME_PERIOD") or "")
        if area not in COUNTRIES or ind not in IND or when is None:
            continue
        try:
            v = float(r.get("OBS_VALUE") or "")
        except ValueError:
            continue
        _, lo, hi = IND[ind]
        # NaN и бесконечность не проходят сравнение с пределами показателя.
        if lo <= v <= hi:
            out.setdefault((area, ind, when[1]), {})[when[0]] = v
    return out


def _since(now: int) -> str:
    g = time.gmtime(now)
    m = g.tm_year * 12 + g.tm_mon - 1 - HISTORY_M
    return f"{m // 12}-{m % 12 + 1:02d}"


# Набор → (адрес без параметров, что за показатель в строке).
SOURCES: dict[str, tuple[str, Callable[[dict[str, str]], str | None]]] = {
    "stes": (STES_URL, lambda r: STES_MEASURE.get(r.get("MEASURE") or "")),
    "cpi": (CPI_URL, lambda r: "cpi"),
    "une": (UNE_URL, lambda r: "une"),
    "gdp": (GDP_URL, lambda r: "gdp"),
}
# Меньше этого рядов — ответ не тот (ОЭСР переделала набор), прошлое лучше.
SOURCE_MIN = {"stes": 20, "cpi": 10, "une": 10, "gdp": 10}


def trend(series: dict[int, float], freq: str, now_month: int) -> Ev | None:
    """Тренд ряда: последнее значение против значения на LAG–LAG_MAX месяцев
    раньше. Старый ряд (не свежее FRESH_M / FRESH_Q) или без пары — None."""
    if not series:
        return None
    last = max(series)
    if now_month - last > (FRESH_Q if freq == "Q" else FRESH_M):
        return None
    prev = [m for m in series if last - LAG_MAX <= m <= last - LAG]
    if not prev:
        return None
    p = max(prev)
    return {"v": round(series[last], 2), "p": round(series[p], 2),
            "at": period_of(last, freq), "pat": period_of(p, freq)}


def direction(ind: str, v: float, p: float) -> int:
    """+1 — хорошо, -1 — плохо, 0 — без изменений (меньше EPS). Разница
    округляется: 100.1 − 100.0 в двоичной дроби — 0.0999…, а это ровно EPS."""
    delta = round(v - p, 6)
    if abs(delta) < EPS:
        return 0
    return 1 if (delta > 0) == (IND[ind][0] > 0) else -1


def color(dirs: dict[str, int]) -> str:
    """Правила владельца 29.12.2026 и 30.12.2026: у каждого блока (PILLARS) —
    доля улучшения его показателей (без изменений — половина); средняя по
    блокам не меньше 2/3 — «g», не больше 1/3 — «r», между — «y»; меньше
    MIN_PILLARS блоков — «n». Дроби — точные (Fraction), без двоичных хвостов."""
    shares = []
    for members in PILLARS.values():
        got = [dirs[i] for i in members if i in dirs]
        if got:
            shares.append(Fraction(sum(got) + len(got), 2 * len(got)))
    if len(shares) < MIN_PILLARS:
        return "n"
    share = sum(shares, Fraction(0)) / len(shares)
    if share >= Fraction(2, 3):
        return "g"
    if share <= Fraction(1, 3):
        return "r"
    return "y"


def phase(cli: Ev | None) -> str | None:
    """Фаза делового цикла по опережающему индикатору (методика ОЭСР): выше
    или ниже нормы и растёт или падает за тот же период, что и тренд."""
    if not cli:
        return None
    delta = round(cli["v"] - cli["p"], 6)
    if delta == 0:
        return None
    if cli["v"] >= CLI_NORM:
        return "up" if delta > 0 else "slow"
    return "rec" if delta > 0 else "down"


def countries(series: Series, now: int) -> dict[str, Ev]:
    """Страна → {"c": цвет, "ph": фаза (если есть), "i": {показатель: тренд и
    направление}}. Инфляция:
    месячный ряд, а нет свежего — квартальный."""
    g = time.gmtime(now)
    now_month = g.tm_year * 12 + g.tm_mon - 1
    out: dict[str, Ev] = {}
    for area in sorted(COUNTRIES):
        inds: dict[str, Ev] = {}
        for ind in IND:
            t = None
            for freq in ("M", "Q"):
                t = trend(series.get((area, ind, freq), {}), freq, now_month)
                if t:
                    break
            if t:
                t["d"] = direction(ind, t["v"], t["p"])
                inds[ind] = t
        if inds:
            c: Ev = {"c": color({k: t["d"] for k, t in inds.items()}), "i": inds}
            ph = phase(inds.get("cli"))
            if ph:
                c["ph"] = ph
            out[area] = c
    return out


def _ok_series(key: object, vals: object) -> bool:
    """Ряд из копии с диска — того вида, что пишет модуль."""
    if not (isinstance(key, str) and isinstance(vals, dict) and vals):
        return False
    parts = key.split("|")
    if len(parts) != 3 or parts[0] not in COUNTRIES or parts[1] not in IND or parts[2] not in ("M", "Q"):
        return False
    _, lo, hi = IND[parts[1]]
    return all(isinstance(m, str) and m.isdigit() and len(m) <= 6 and type(v) in (int, float)
               and lo <= v <= hi for m, v in vals.items())


def _load() -> None:
    """Копия рядов с диска — один раз после запуска: ОЭСР молчит, а глобус
    не пустеет."""
    with _lock:
        if _st.loaded or not _st.dir:
            _st.loaded = True
            return
        _st.loaded = True
        path = os.path.join(_st.dir, SAVED)
    try:
        with open(path, "rb") as f:
            got = json.loads(f.read(PAGE_MAX + 1), parse_constant=_reject)
    except (OSError, ValueError, RecursionError):
        return
    if not isinstance(got, dict):
        return
    with _lock:
        for name in SOURCES:
            part = got.get(name)
            if name in _st.src or not isinstance(part, dict) or not part:
                continue
            if all(_ok_series(k, v) for k, v in part.items()):
                ser = {(a, i, f): {int(m): float(v) for m, v in vals.items()}
                       for k, vals in part.items() for a, i, f in [k.split("|")]}
                # Спросить ОЭСР — сразу: копия могла устареть.
                _st.src[name] = (float("-inf"), ser)


def _reject(_: str) -> float:
    raise ValueError("не число")


def _save() -> None:
    with _lock:
        if not _st.dir:
            return
        body = json.dumps({name: {"|".join(k): {str(m): v for m, v in vals.items()} for k, vals in ser.items()}
                           for name, (_, ser) in _st.src.items()}, separators=(",", ":"))
        path = os.path.join(_st.dir, SAVED)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body)
        os.replace(tmp, path)
    except OSError as e:
        _log(f"копия рядов: {type(e).__name__}")
        with contextlib.suppress(OSError):
            os.remove(tmp)


def _sources(now: int) -> Series:
    """Ряды всех наборов: устаревшие — перечитать; не ответила ОЭСР — прошлые."""
    _load()
    mono = time.monotonic()
    changed = False
    for name, (url, pick) in SOURCES.items():
        with _lock:
            due = _st.src.get(name, (float("-inf"), {}))[0]
        if mono < due:
            continue
        got = parse_csv(_fetch(f"{url}?startPeriod={_since(now)}&format=csv", PAGE_MAX), pick)
        with _lock:
            if len(got) >= SOURCE_MIN[name]:
                _st.src[name] = (mono + SRC_TTL, got)
                changed = True
            else:
                _log(f"{name}: рядов нет ({len(got)}) — прошлые, снова через {RETRY / 60:.0f} мин")
                _st.src[name] = (mono + RETRY, _st.src.get(name, (0.0, {}))[1])
    if changed:
        _save()
    out: Series = {}
    with _lock:
        for _, ser in _st.src.values():
            out.update(ser)
    return out


def build() -> Ev:
    """Ответ: {"ok": true, "at": время, "countries": {ISO3: {"c", "i"}}}."""
    now = _now()
    _dl.at = time.monotonic() + BUDGET
    try:
        series = _sources(now)
    finally:
        _dl.at = 0.0
    return {"ok": True, "at": now, "countries": countries(series, now)}


def _run() -> None:
    try:
        r = build()
    except Exception as e:  # noqa: BLE001 — сбой сборки не роняет сервер: остаётся прошлый ответ
        _log(f"сборка: {type(e).__name__}: {e}")
        r = None
    with _lock:
        if r is not None and r["countries"]:
            _st.hit = (time.monotonic(), r)
        elif r is not None:
            _log("сборка: ни одной страны — прошлый ответ")
        _st.job = None
    _busy.clear()


def data(wait: float = BUDGET + 5) -> Ev:
    """Ответ /api/macro. Свежий — из кэша; устаревший — сразу, а новый
    собирается в фоне одним потоком; первого ещё нет — ждём его не дольше wait."""
    with _lock:
        hit = _st.hit
        fresh = hit is not None and time.monotonic() - hit[0] < TTL
        job = _st.job
        if not fresh and job is None and not _busy.is_set():
            _busy.set()
            job = threading.Thread(target=_run, name="macro", daemon=True)
            _st.job = job
            job.start()
    if hit is None and job is not None:
        job.join(wait)
        with _lock:
            hit = _st.hit
    return hit[1] if hit else {"ok": False, "error": "no_data"}


def set_cache_dir(path: str | None) -> None:
    """Где держать копию рядов (None — нигде)."""
    with _lock:
        _st.dir = path
        _st.loaded = False
