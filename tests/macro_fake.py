"""Выдуманные наборы ОЭСР, Евростата, Всемирного банка и МОТ для тестов
макро-глобуса (wt_macro).

Устройство ответов — как у настоящих источников на 30.12.2026 (CSV OECD Data
Explorer: REF_AREA, FREQ, MEASURE, TIME_PERIOD, OBS_VALUE; JSON-stat 2.0
Евростата; JSON API Всемирного банка: [страница, строки]; CSV ILOSTAT:
ref_area, …, time, obs_value, obs_status), но цифры
придуманы: ни одной копии чужих данных в репозитории. «Сейчас» — NOW
(10.01.2027), месяц сейчас — январь 2027.

Ряды — для модели (норма страны и обычные колебания): долгая история —
«пила» вокруг base (±AMP), затем последние TAIL точек — шаг step за точку
(хорошо или плохо) или ровно base («как обычно»).
"""
import csv
import io
import json

NOW = 1799582400  # 2027-01-10 12:00 UTC


def months(y0, m0, y1, m1):
    out = []
    y, m = y0, m0
    while (y, m) <= (y1, m1):
        out.append(f"{y}-{m:02d}")
        y, m = y + (m == 12), m % 12 + 1
    return out


def quarters(y0, y1, q1):
    return [f"{y}-Q{q}" for y in range(y0, y1 + 1) for q in range(1, 5) if (y, q) <= (y1, q1)]


MONTHS = months(2022, 1, 2026, 11)     # 59 месяцев, последний — ноябрь 2026
SHORT = months(2025, 12, 2026, 11)     # 12 месяцев: нормы страны не знаем
STALE = months(2021, 1, 2025, 12)      # кончился в 2025 — не свежий
WB_MONTHS = months(2021, 1, 2026, 7)   # у Всемирного банка — до июля 2026
QUARTERS = quarters(2020, 2026, 3)     # 27 кварталов, последний — Q3 2026
AMP = 0.2
TAIL = 4

# Шаг за точку в конце ряда: хорошо (G), плохо (B), «как обычно» (F).
# У инфляции хорошо — к цели 2 %: с 3.0 вниз по 0.25 (последнее — ровно 2.0);
# «как обычно» у инфляции — 3.5 (на полторы цели выше: уровень 0).
STEP = {"G": 0.5, "B": -0.5, "F": 0.0}
BASE = {"cpi": 3.0, "une": 5.0, "gdp": 1.5, "ip": 1.0, "cli": 100.0}
SIGN = {"cpi": -1, "une": -1, "gdp": 1, "ip": 1, "cli": 1}


def values(ind, shape, n, base=None):
    """n значений: пила вокруг base, в конце — TAIL шагов по shape."""
    b = base if base is not None else (3.5 if ind == "cpi" and shape == "F" else BASE[ind])
    step = STEP[shape] * SIGN[ind]
    if ind == "cpi" and shape == "G":
        step = -0.25
    head = [b + AMP * (1 if i % 2 == 0 else -1) for i in range(n - TAIL)]
    return head + [b + step * (j + 1) for j in range(TAIL)]


# Страна → [(источник, показатель, частота, вид, база)]. Источник: o — ОЭСР,
# e — Евростат, w — Всемирный банк, i — МОТ; частота: M, Q, S (короткий), X (старый).
G, B, F = "G", "B", "F"
ALL_O = [("o", "cpi", "M", G), ("o", "une", "M", G), ("o", "gdp", "Q", G), ("o", "cli", "M", G)]
PROFILE = {
    # Всё хорошо (и промышленность от Всемирного банка) → зелёный, подъём.
    "USA": [*ALL_O, ("w", "ip", "M", G)],
    # Всё плохо → красный, спад.
    "DEU": [("o", "cpi", "M", B), ("o", "une", "M", B), ("o", "gdp", "Q", B), ("o", "cli", "M", B)],
    # Без инфляции; рост: ВВП хорошо, индикатор плохо; безработица как обычно → жёлтый.
    "JPN": [("o", "une", "M", F), ("o", "gdp", "Q", G), ("o", "cli", "M", B)],
    # Инфляция только квартальная (как у Австралии); индикатор не сдвинулся — фазы нет.
    "AUS": [("o", "cpi", "Q", G), ("o", "une", "M", G), ("o", "gdp", "Q", G), ("o", "cli", "M", F)],
    # Инфляция ОЭСР кончилась в 2025 — берётся Евростат; безработица — ОЭСР (она первая).
    "FRA": [("o", "cpi", "X", G), ("e", "cpi", "M", G), ("o", "une", "M", G), ("e", "une", "M", B),
            ("o", "gdp", "Q", G), ("o", "cli", "M", G)],
    # Только инфляция → один блок, мало данных.
    "ARG": [("o", "cpi", "M", G)],
    # Фазы: индикатор выше нормы, но падает — замедление; ниже, но растёт — восстановление.
    "GBR": [("o", "cpi", "M", F), ("o", "une", "M", F), ("o", "gdp", "Q", F), ("o", "cli", "M", B, 103.0)],
    "ITA": [("o", "cpi", "M", F), ("o", "une", "M", F), ("o", "gdp", "Q", F), ("o", "cli", "M", G, 97.0)],
    # Всё как обычно → индекс 50, жёлтый, фазы нет.
    "CAN": [("o", "cpi", "M", F), ("o", "une", "M", F), ("o", "gdp", "Q", F), ("o", "cli", "M", F)],
    # Только Евростат.
    "BGR": [("e", "cpi", "M", G), ("e", "une", "M", G), ("e", "gdp", "Q", G)],
    # Евростат пишет Грецию EL; Сербия — официальный кандидат в ЕС.
    "GRC": [("e", "cpi", "M", B), ("e", "une", "M", B)],
    "SRB": [("e", "cpi", "M", F), ("e", "gdp", "Q", F)],
    # Только Всемирный банк, всё плохо.
    # Безработица МОТ хорошая, но Всемирный банк раньше по SRC_ORDER — берётся его.
    "KEN": [("w", "cpi", "M", B), ("w", "une", "M", B), ("w", "ip", "M", B), ("w", "gdp", "Q", B), ("i", "une", "M", G)],
    # Безработица только у МОТ, квартальная, без сезонной поправки: движение —
    # к тому же кварталу год назад.
    "BOL": [("w", "cpi", "M", G), ("i", "une", "Q", G)],
    # Только безработица МОТ, месячная → один блок, серый.
    "DOM": [("i", "une", "M", B)],
    # Безработица — всего 12 месяцев: нормы страны нет, только движение.
    "CHL": [("o", "cpi", "M", G), ("o", "une", "S", G)],
}
# Заполнение, чтобы рядов в наборе было не меньше SOURCE_MIN.
FILL_O = ["MEX", "BRA", "ESP", "KOR", "CHN", "IND", "TUR", "POL", "NLD", "ISR"]
FILL_E = ["BEL", "AUT", "PRT", "IRL", "FIN", "SWE", "DNK", "CZE", "HUN", "ROU"]
FILL_W = ["PER", "PHL", "THA", "VNM", "PAK", "NGA", "EGY", "MAR", "UKR", "KAZ"]
FILL_I = ["URY", "PRY", "ECU", "GTM", "HND", "SLV", "NIC", "PAN", "CRI", "JAM"]
FILL_IQ = ["ARM", "AZE", "MNG", "LKA", "BGD", "NPL", "TUN", "JOR", "ZAF", "NAM"]
for _c in FILL_O:
    PROFILE[_c] = [("o", i, "Q" if i == "gdp" else "M", F) for i in ("cpi", "une", "gdp", "cli")]
for _c in FILL_E:
    PROFILE[_c] = [("e", i, "Q" if i == "gdp" else "M", F) for i in ("cpi", "une", "gdp")]
for _c in FILL_W:
    PROFILE[_c] = [("w", i, "M", F) for i in ("cpi", "une", "ip")] + [("w", "gdp", "Q", F)]
for _c in FILL_I:
    PROFILE[_c] = [("i", "une", "M", F)]
for _c in FILL_IQ:
    PROFILE[_c] = [("i", "une", "Q", F)]
A2 = {"GRC": "EL", "SRB": "RS", "XKX": "XK", "USA": "US", "JPN": "JP", "GBR": "UK", "FRA": "FR", "BGR": "BG", "BEL": "BE", "AUT": "AT", "PRT": "PT", "IRL": "IE",
      "FIN": "FI", "SWE": "SE", "DNK": "DK", "CZE": "CZ", "HUN": "HU", "ROU": "RO"}


def periods(src, freq):
    if freq == "Q":
        return QUARTERS
    if freq == "S":
        return SHORT
    if freq == "X":
        return STALE
    return WB_MONTHS if src == "w" else MONTHS


def series():
    """(источник, показатель, страна) → [(период, значение)]."""
    out = {}
    for area, rows in PROFILE.items():
        for src, ind, freq, shape, *base in rows:
            ps = periods(src, freq)
            out.setdefault((src, ind, area), []).extend(zip(ps, values(ind, shape, len(ps), *base), strict=True))
    return out


def csv_bytes(rows, measure=False):
    """rows: [(страна, частота, показатель ОЭСР или "", период, значение)]."""
    buf = io.StringIO()
    cols = ["DATAFLOW", "REF_AREA", "FREQ"] + (["MEASURE"] if measure else []) + ["TIME_PERIOD", "OBS_VALUE"]
    w = csv.writer(buf)
    w.writerow(cols)
    for area, freq, meas, period, val in rows:
        w.writerow(["X:Y(1.0)", area, freq] + ([meas] if measure else []) + [period, val])
    return buf.getvalue().encode()


def jsonstat(rows):
    """rows: [(гео двумя буквами, период, значение)] → JSON-stat 2.0 Евростата
    (измерения freq, unit, geo, time; у freq и unit — по одному значению)."""
    geos = sorted({g for g, _, _ in rows})
    times = sorted({t for _, t, _ in rows})
    gi = {g: k for k, g in enumerate(geos)}
    ti = {t: k for k, t in enumerate(times)}
    value = {str(gi[g] * len(times) + ti[t]): v for g, t, v in rows}
    return json.dumps({
        "version": "2.0", "class": "dataset", "id": ["freq", "unit", "geo", "time"], "size": [1, 1, len(geos), len(times)],
        "value": value, "dimension": {
            "freq": {"category": {"index": {"M": 0}}}, "unit": {"category": {"index": {"PC": 0}}},
            "geo": {"category": {"index": gi}}, "time": {"category": {"index": ti}}},
    }).encode()


def wb_json(rows):
    """rows: [(ISO3, «2026M07», значение или None)] → ответ API Всемирного банка."""
    body = [{"indicator": {"id": "X"}, "country": {"id": a, "value": a}, "countryiso3code": "", "date": d, "value": v}
            for a, d, v in rows]
    return json.dumps([{"page": 1, "pages": 1, "per_page": 32000, "total": len(body)}, body]).encode()


def ilo_csv(rows):
    """rows: [(ISO3, «2026M06», значение, пометка)] → CSV ILOSTAT."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ref_area", "source", "indicator", "sex", "classif1", "time", "obs_value", "obs_status"])
    for area, t, v, st in rows:
        w.writerow([area, "BA:1", "UNE_DEAP_SEX_AGE_RT", "SEX_T", "AGE_YTHADULT_YGE15", t, v, st])
    return buf.getvalue().encode()


def levels(points, lag=12):
    """Рост г/г по месяцам (кварталам: lag=4) → уровни (первый год — 100):
    yoy() сервера вернёт из них тот же рост."""
    out, lv = [], []
    for k, (p, v) in enumerate(points):
        lv.append(100.0 if k < lag else lv[k - lag] * (1 + v / 100))
        out.append((p, lv[-1]))
    return out


def wb_date(p):
    return p.replace("-Q", "Q") if "Q" in p else p.replace("-", "M")


def build_pages():
    s = series()
    o = {i: [] for i in ("cpi", "une", "gdp", "cli")}
    e = {i: [] for i in ("cpi", "une", "gdp")}
    w = {i: [] for i in ("cpi", "une", "ip", "gdp")}
    i = {"M": [], "Q": []}
    for (src, ind, area), pts in s.items():
        if src == "o":
            o[ind] += [(area, "Q" if "Q" in p else "M", "LI" if ind == "cli" else "", p, f"{v:.4f}") for p, v in pts]
        elif src == "e":
            e[ind] += [(A2[area], p, round(v, 4)) for p, v in pts]
        elif src == "i":
            i["Q" if "Q" in pts[0][0] else "M"] += [(area, wb_date(p), f"{v:.3f}", "") for p, v in pts]
        else:
            lv = levels(pts) if ind == "ip" else levels(pts, 4) if ind == "gdp" else pts
            w[ind] += [(area, wb_date(p), v) for p, v in lv]
    # Мусор, который разбор обязан пропустить: агрегат, чужая страна, плохие
    # период и числа, чужой показатель.
    junk = [("OECD", "M", "LI", "2026-11", "100"), ("XXX", "M", "LI", "2026-11", "100"),
            ("USA", "M", "LI", "2026-13", "100"), ("USA", "M", "LI", "2026-11", "NaN"),
            ("USA", "M", "LI", "2026-11", ""), ("USA", "M", "LI", "2026-11", "1e9"), ("USA", "M", "XX", "2026-11", "100")]
    e_junk = [("EA20", "2026-11", 2.0), ("XX", "2026-11", 2.0), ("BG", "2026M11", 2.0)]
    # Страны вне ЕС, ЕАСТ и кандидатов (Косово — «потенциальный»): по условиям
    # Евростата их данные — только некоммерческие, разбор обязан их отбросить.
    for a2 in ("XK", "US", "JP", "UK"):
        e_junk += [(a2, p, v) for p, v in zip(MONTHS, values("cpi", "G", len(MONTHS)), strict=True)]
    w_junk = [("AME", "2026M07", 2.0), ("", "2026M07", 2.0), ("USA", "2026M07", None), ("USA", "2026Q5", 2.0), ("USA", "2026M13", 2.0)]
    # МОТ: «U» — ненадёжное значение (мимо), агрегат, плохие период и число.
    i_junk = [("DOM", "2026M12", "1.0", "U"), ("X01", "2026M11", "5", ""), ("DOM", "2026M13", "5", ""),
              ("DOM", "2026-11", "5", ""), ("DOM", "2026M11", "abc", "")]
    return {
        "DF_CLI": csv_bytes(o["cli"] + junk, measure=True),
        "DF_PRICES_ALL": csv_bytes([*o["cpi"], ("USA", "M", "", "2026-11", "inf")]),
        "DF_IALFS_UNE_M": csv_bytes([*o["une"], ("USA", "M", "", "2026-11", "-5")]),
        "DF_QNA": csv_bytes([*o["gdp"], ("USA", "Q", "", "2026-Q5", "1")]),
        "prc_hicp_minr": jsonstat(e["cpi"] + e_junk),
        "une_rt_m": jsonstat(e["une"]),
        "namq_10_gdp": jsonstat(e["gdp"]),
        "CPTOTSAXNZGY": wb_json(w["cpi"] + w_junk),
        "UNEMPSA_": wb_json(w["une"]),
        "IPTOTSAKD": wb_json(w["ip"]),
        "NYGDPMKTPSAKD": wb_json(w["gdp"]),
        "UNE_DEAP_SEX_AGE_RT_M": ilo_csv(i["M"] + i_junk),
        "UNE_DEAP_SEX_AGE_RT_Q": ilo_csv(i["Q"]),
    }


PAGES = build_pages()
# Набор источника → часть его адреса (ключ PAGES).
PART = {"oecd_cli": "DF_CLI", "oecd_cpi": "DF_PRICES_ALL", "oecd_une": "DF_IALFS_UNE_M", "oecd_gdp": "DF_QNA",
        "estat_cpi": "prc_hicp_minr", "estat_une": "une_rt_m", "estat_gdp": "namq_10_gdp",
        "wb_cpi": "CPTOTSAXNZGY", "wb_une": "UNEMPSA_", "wb_ip": "IPTOTSAKD", "wb_gdp": "NYGDPMKTPSAKD",
        "ilo_une_m": "UNE_DEAP_SEX_AGE_RT_M", "ilo_une_q": "UNE_DEAP_SEX_AGE_RT_Q"}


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
