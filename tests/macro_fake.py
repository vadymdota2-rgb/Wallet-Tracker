"""Выдуманные наборы ОЭСР для тестов макро-глобуса (wt_macro).

CSV — того же устройства, что у OECD Data Explorer на 29.12.2026 (столбцы
REF_AREA, FREQ, MEASURE, TIME_PERIOD, OBS_VALUE), но цифры придуманы: ни
одной копии чужих данных в репозитории. «Сейчас» — NOW (10.01.2027), месяц
сейчас — январь 2027; свежий месячный ряд — с августа 2026.
"""
import calendar
import csv
import io

NOW = 1799582400  # 2027-01-10 12:00 UTC


def ts(y, mo, d, h=0):
    return calendar.timegm((y, mo, d, h, 0, 0))


def months(y0, m0, y1, m1):
    out = []
    y, m = y0, m0
    while (y, m) <= (y1, m1):
        out.append(f"{y}-{m:02d}")
        y, m = y + (m == 12), m % 12 + 1
    return out


MONTHS = months(2025, 10, 2026, 11)
STALE = months(2025, 1, 2025, 12)
QUARTERS = ["2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3"]


def csv_bytes(rows, measure=False):
    """rows: [(страна, частота, показатель ОЭСР или "", период, значение)]."""
    buf = io.StringIO()
    cols = ["DATAFLOW", "REF_AREA", "FREQ"] + (["MEASURE"] if measure else []) + ["TIME_PERIOD", "OBS_VALUE"]
    w = csv.writer(buf)
    w.writerow(cols)
    for area, freq, meas, period, val in rows:
        w.writerow(["X:Y(1.0)", area, freq] + ([meas] if measure else []) + [period, val])
    return buf.getvalue().encode()


def line(area, freq, meas, periods, base, slope):  # noqa: PLR0913 — ряд целиком: страна, частота, показатель, периоды, начало, наклон
    """Ряд: base + slope × номер периода (у трёх месяцев изменение — 3 × slope)."""
    return [(area, freq, meas, p, f"{base + slope * i:.4f}") for i, p in enumerate(periods)]


# Наклон ряда на месяц (квартал): 0.1 → изменение за три месяца 0.3 (тренд есть),
# 0 → без изменений. Хорошо: cpi, une — вниз; gdp, cli, bci, cci — вверх.
UP, DN, FLAT = 0.1, -0.1, 0.0
PROFILE = {
    # Всё хорошо, доверие потребителей — без изменений → зелёный.
    "USA": {"cpi": DN, "une": DN, "gdp": UP, "cli": UP, "bci": UP, "cci": FLAT},
    # Почти всё плохо → красный.
    "DEU": {"cpi": UP, "une": UP, "gdp": DN, "cli": DN, "bci": UP, "cci": FLAT},
    # Без инфляции, поровну → жёлтый.
    "JPN": {"une": FLAT, "gdp": UP, "cli": DN, "bci": UP, "cci": DN},
    # Инфляция только квартальная (как у Австралии) — хорошо.
    "AUS": {"cpi_q": DN, "une": DN, "gdp": UP, "cli": FLAT, "bci": FLAT, "cci": FLAT},
    # Инфляция старая (ряд кончился в 2025) — не считается.
    "FRA": {"cpi_stale": DN, "une": DN, "gdp": UP, "cli": UP, "bci": DN, "cci": DN},
    # Только два показателя → мало данных.
    "ARG": {"cpi": DN, "gdp": DN},
    # Фазы цикла: опережающий индикатор выше нормы, но падает — замедление;
    # ниже нормы, но растёт — восстановление (cli_base — начало ряда).
    "GBR": {"cpi": FLAT, "une": FLAT, "gdp": FLAT, "cli": DN, "cli_base": 102.0, "bci": FLAT, "cci": FLAT},
    "ITA": {"cpi": FLAT, "une": FLAT, "gdp": FLAT, "cli": UP, "cli_base": 97.0, "bci": FLAT, "cci": FLAT},
}
# Заполнение, чтобы наборов было столько, сколько у настоящей ОЭСР (SOURCE_MIN).
FILLER = ["CAN", "MEX", "BRA", "ESP", "KOR", "CHN", "IND", "TUR", "POL", "NLD"]
STES = {"cli": "LI", "bci": "BCICP", "cci": "CCICP"}


def build_pages():
    stes, cpi, une, gdp = [], [], [], []
    prof = dict(PROFILE)
    for c in FILLER:
        prof[c] = {"cpi": FLAT, "une": FLAT, "gdp": FLAT, "cli": FLAT, "bci": FLAT, "cci": FLAT}
    for area, p in prof.items():
        for ind, s in p.items():
            if ind == "cli_base":
                continue
            if ind in STES:
                stes += line(area, "M", STES[ind], MONTHS, p.get("cli_base", 100.0) if ind == "cli" else 100.0, s)
            elif ind == "cpi":
                cpi += line(area, "M", "", MONTHS, 3.0, s)
            elif ind == "cpi_q":
                cpi += line(area, "Q", "", QUARTERS, 3.0, s * 3)
            elif ind == "cpi_stale":
                cpi += line(area, "M", "", STALE, 3.0, s)
            elif ind == "une":
                une += line(area, "M", "", MONTHS, 5.0, s)
            elif ind == "gdp":
                gdp += line(area, "Q", "", QUARTERS, 1.5, s * 3)
    # Мусор, который разбор обязан пропустить: агрегат, чужая страна, плохие
    # период и числа, показатель не из списка.
    junk = [("OECD", "M", "LI", "2026-11", "100"), ("XXX", "M", "LI", "2026-11", "100"),
            ("USA", "M", "LI", "2026-13", "100"), ("USA", "M", "LI", "2026-11", "NaN"),
            ("USA", "M", "LI", "2026-11", ""), ("USA", "M", "LI", "2026-11", "1e9"), ("USA", "M", "XX", "2026-11", "100")]
    return {
        "DF_CLI": csv_bytes(stes + junk, measure=True),
        "DF_PRICES_ALL": csv_bytes([*cpi, ("USA", "M", "", "2026-11", "inf")]),
        "DF_IALFS_UNE_M": csv_bytes([*une, ("USA", "M", "", "2026-11", "-5")]),
        "DF_QNA": csv_bytes([*gdp, ("USA", "Q", "", "2026-Q5", "1")]),
    }


PAGES = build_pages()


class Net:
    """Подставная сеть: часть адреса → ответ (bytes, None — молчит)."""

    def __init__(self, over=None):
        self.routes = dict(PAGES)
        self.routes.update(over or {})
        self.urls = []

    def fetch(self, url, limit):
        self.urls.append(url)
        for part, body in self.routes.items():
            if part in url:
                return body if body is None or len(body) <= limit else None
        return None
