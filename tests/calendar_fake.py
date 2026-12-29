"""Выдуманные источники календаря (wt_calendar) для тестов.

Страницы — того же устройства, что у ведомств и бирж на 29.12.2026, но
целиком придуманные: ни одной копии чужой страницы в репозитории.
«Сейчас» — NOW (воскресенье 10.01.2027, 12:00 UTC).
"""
import calendar
import json

DAY = 86400
NOW = 1799582400  # 2027-01-10 12:00 UTC


def ts(y, mo, d, h=0, mi=0):
    """UTC → unix, с."""
    return calendar.timegm((y, mo, d, h, mi, 0))


def bls_ics(events):
    """events: [(SUMMARY, "YYYYMMDDTHHMMSS")]. Одна строка — с переносом
    по правилам iCalendar (продолжение начинается с пробела)."""
    out = ["BEGIN:VCALENDAR", "PRODID:-//Example//Schedule//EN", "X-WR-TIMEZONE:US-Eastern"]
    for i, (summary, start) in enumerate(events):
        out += ["BEGIN:VEVENT", f"UID:{i}@example", f"DTSTART;TZID=US-Eastern:{start}", "DURATION:PT1H"]
        if len(summary) > 20:
            out += [f"SUMMARY:{summary[:12]}", f" {summary[12:]}"]
        else:
            out.append(f"SUMMARY:{summary}")
        out.append("END:VEVENT")
    out.append("END:VCALENDAR")
    return "\r\n".join(out).encode()


def bea_json(rel):
    """rel: {название выпуска: [ISO с +00:00]}."""
    return json.dumps({k: {"release_dates": v} for k, v in rel.items()}).encode()


def census_html(rows):
    """rows: [(название, "YYYYMMDDHHMM")]."""
    body = "".join(
        f'<tr height="20"><td height="20"><a href="/x">{name}</a></td><td>date</td><td>8:30 AM</td>'
        f'<td>Month</td><td class="hiden">A{code}</td><td class="hiden">A000000</td></tr>'
        for name, code in rows)
    return f"<html><table><tr><th>Indicator</th></tr>{body}</table></html>".encode()


def ecb_html(rows):
    """rows: [("dd/mm/yyyy", текст)]."""
    body = "".join(f"<dt> \n{d}\n</dt>\n<dd>        \n{what} \n</dd>" for d, what in rows)
    return f"<html><dl>{body}</dl></html>".encode()


def boe_html(years):
    """years: [(год, "confirmed"|"provisional", ["Thursday 4 February", ...])]."""
    body = ""
    for y, kind, dates in years:
        body += f"<h3>{y} {kind} dates</h3>"
        body += "".join(f"<p>{d}&nbsp;</p><p>MPC Summary and minutes</p>" for d in dates)
    return f"<html><body><h2>Monetary Policy Committee dates</h2>{body}<p>Next due: 4 February 2027</p></body></html>".encode()


def boj_html(years):
    """years: [(год, ["Jan. 21 (Thurs.), 22 (Fri.)", ...])]."""
    body = ""
    for y, rows in years:
        trs = "".join(f"<tr><td>{r}</td><td>-</td><td>Feb. 1 (Mon.)</td></tr>" for r in rows)
        body += f"<p>Table : {y}</p><table><tr><th>Date of MPM</th></tr>{trs}</table>"
    return f"<html><body>{body}</body></html>".encode()


def fed_html(years):
    """years: [(год, [(месяц, "26-27"), ...])]."""
    body = ""
    for i, (y, rows) in enumerate(years):
        body += f'<div class="panel-heading"><h4><a id="{4000 + i}">{y} FOMC Meetings</a></h4></div>'
        for mon, date in rows:
            body += (f'<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>{mon}</strong></div>'
                     f'<div class="fomc-meeting__date col-xs-4">{date}</div></div>')
    return f"<html><body>{body}</body></html>".encode()


def okx_json(rows):
    """rows: [(title, pTime мс, url)]."""
    return json.dumps({"code": "0", "msg": "", "data": [{"details": [
        {"annType": "x", "title": t, "url": u, "pTime": str(p)} for t, p, u in rows]}]}).encode()


def bybit_json(rows):
    """rows: [(title, publishTime мс, url)]."""
    return json.dumps({"retCode": 0, "retMsg": "OK", "result": {"total": len(rows), "list": [
        {"title": t, "url": u, "publishTime": p, "dateTimestamp": p} for t, p, u in rows]}}).encode()


# Расписания вокруг NOW (окно ленты — с 03.01 по 24.02.2027).
BLS = bls_ics([
    ("Job Openings and Labor Turnover Survey", "20270105T100000"),
    ("Employment Situation", "20270108T083000"),
    ("Consumer Price Index", "20270113T083000"),
    ("Real Earnings", "20270113T083000"),             # не берём
    ("Producer Price Index", "20270114T083000"),
    ("Employment Situation", "20270205T083000"),
    ("Consumer Price Index", "20261210T083000"),       # до окна
])
BEA = bea_json({
    "Gross Domestic Product": ["2027-01-28T13:30:00+00:00", "2027-02-25T13:30:00+00:00"],
    "Personal Income and Outlays": ["2027-01-28T13:30:00+00:00"],
    # У BEA бывают дубли одной даты — в ленте одно событие.
    "U.S. International Trade in Goods and Services": ["2027-01-07T13:30:00+00:00", "2027-01-07T13:30:00+00:00",
                                                        "2027-02-04T13:30:00+00:00"],
    "Travel and Tourism Satellite Account": ["2027-01-20T13:30:00+00:00"],   # не берём
})
CENSUS = census_html([
    ("Advance Monthly Sales for Retail and Food Services", "202701150830"),
    ("Advance Report on Durable Goods--Manufacturers' Shipments, Inventories and Orders", "202701271000"),
    ("New Residential Construction (Building Permits, Housing Starts, and Housing Completions)", "202701200830"),
    ("New Residential Sales", "202701261000"),
    ("Business Formation Statistics", "202701131000"),  # не берём
])
ECB = ecb_html([
    ("03/02/2027", "Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)"),
    ("04/02/2027", "Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference"),
    ("24/02/2027", "Governing Council of the ECB: non-monetary policy meeting (virtual)"),
    ("17/03/2027", "Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)"),
    ("18/03/2027", "Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference"),
])
BOE = boe_html([(2027, "confirmed", ["Thursday 4 February", "Thursday 18 March"]),
                (2028, "provisional", ["Thursday 3 February", "Thursday 9 March"])])
BOJ = boj_html([(2027, ["Jan. 21 (Thurs.), 22 (Fri.)", "Mar. 17 (Wed.), 18 (Thurs.)", "Apr. 30 (Thurs.), May 1 (Fri.)"])])
FED = fed_html([(2026, [("December", "8-9*")]),
                (2027, [("January", "26-27"), ("February", "3 (notation vote)"), ("March", "16-17*"),
                        ("April/May", "30-1"), ("June", "8-9*")])])
OKX_NEW = okx_json([("OKX will launch ABC/USDT for spot trading", (NOW - 2 * DAY) * 1000, "https://www.okx.com/en-us/help/abc"),
                    ("OKX will list OLD", (NOW - 9 * DAY) * 1000, "https://www.okx.com/en-us/help/old")])
OKX_DEL = okx_json([("OKX to delist XYZ spot pairs", (NOW - 1 * DAY) * 1000, "https://www.okx.com/en-us/help/xyz")])
BYBIT_NEW = bybit_json([("New listing: DEF/USDT", (NOW - 3 * DAY) * 1000, "https://announcements.bybit.com/en/article/def")])
BYBIT_DEL = bybit_json([])

PAGES = {
    "www.bls.gov": BLS, "apps.bea.gov": BEA, "www.census.gov": CENSUS, "www.ecb.europa.eu": ECB,
    "www.bankofengland.co.uk": BOE, "www.boj.or.jp": BOJ, "www.federalreserve.gov": FED,
    "announcements-new-listings": OKX_NEW, "announcements-delistings": OKX_DEL,
    "type=new_crypto": BYBIT_NEW, "type=delistings": BYBIT_DEL,
}


class Net:
    """Подставная сеть: часть адреса → ответ (bytes, None — молчит)."""

    def __init__(self, over=None):
        self.routes = dict(PAGES)
        self.routes.update(over or {})
        self.urls = []

    def fetch(self, url, limit):
        self.urls.append(url)
        for part, body in sorted(self.routes.items(), key=lambda kv: -len(kv[0])):
            if part in url:
                return body if body is None or len(body) <= limit else None
        return None


def opt_reply(px=50_000.0, rows=None):
    """Ответ модуля опционов: экспирации с интересом в монетах."""
    rows = rows if rows is not None else [
        {"ts": ts(2027, 1, 29, 8), "c": 9000.0, "p": 6000.0, "mp": 98000.0},   # $750M, BTC
        {"ts": ts(2027, 1, 15, 8), "c": 1000.0, "p": 500.0, "mp": 97000.0},    # $75M — мало
    ]
    return {"ok": True, "px": px, "exp": rows}


def unl_reply():
    return {"ok": True, "items": [
        {"ts": ts(2027, 1, 20), "sym": "ARB", "name": "Arbitrum", "usd": 60e6, "pct": 1.2, "kind": "team"},
        {"ts": ts(2027, 1, 21), "sym": "SMALL", "name": "Small", "usd": 5e6, "pct": 3.0, "kind": "team"},
        {"ts": ts(2027, 1, 22), "sym": "OP", "name": "Optimism", "usd": 20e6, "pct": 2.5, "kind": "cliff"},
    ]}
