"""Выдуманные источники календаря (wt_calendar) для тестов.

Страницы — того же устройства, что у ведомств на 29.12.2026, но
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


def boj_html(years):
    """years: [(год, ["Jan. 21 (Thurs.), 22 (Fri.)", ...])]."""
    body = ""
    for y, rows in years:
        trs = "".join(f"<tr><td>{r}</td><td>-</td><td>Feb. 1 (Mon.)</td></tr>" for r in rows)
        body += f"<p>Table : {y}</p><table><tr><th>Date of MPM</th></tr>{trs}</table>"
    return f"<html><body>{body}</body></html>".encode()


def boc_html(rows):
    """rows: [("Month D, YYYY", заголовок, "HH:MM")] — ближайшие события банка."""
    body = "".join(
        f"<article class=\"media\" id='post-{i}'><div class=\"media-body\">"
        f"<span class='media-date pull-right'>{d}</span>\n<h3 class=\"media-heading\">\n"
        f'<a href="https://example.invalid/{i}">{title}</a>\n</h3>'
        f"<div class='media-excerpt'><p>{tm} (ET)<br />\nText.</p></div></div></article>"
        for i, (d, title, tm) in enumerate(rows))
    return f"<html><body>{body}</body></html>".encode()


def rba_html(years):
    """years: [(год, [(месяц строки, ячейка Monetary Policy Board)])]."""
    body = ""
    for y, rows in years:
        trs = "".join(f'<tr><th scope="row">{mon}</th><td>{cell}</td><td></td></tr>' for mon, cell in rows)
        body += (f'<table class="table-linear"><caption class="no-wrap">\nBoard meeting schedule {y}\n</caption>'
                 f"<tbody><tr><th colspan=\"3\">January</th></tr>{trs}</tbody></table>")
    return f"<html><body>{body}</body></html>".encode()


def snb_html(rows):
    """rows: [("dd.mm.yyyy", "HH:MM", заголовок)]."""
    body = "".join(
        f'<li class="col-12 link-list-item"><a href="/x.ics"><div class="publication-meta">'
        f'<span class="publication-date h-typo-small">{d}</span>\n<span class="publication-type h-typo-small-bold">{tm}</span>'
        f'</div><div class="publication-title"><h3 class="h-typo-t5">{title}</h3></div></a></li>'
        for d, tm, title in rows)
    return f"<html><body><ul>{body}</ul></body></html>".encode()


def fed_html(years):
    """years: [(год, [(месяц, "26-27"), ...])]."""
    body = ""
    for i, (y, rows) in enumerate(years):
        body += f'<div class="panel-heading"><h4><a id="{4000 + i}">{y} FOMC Meetings</a></h4></div>'
        for mon, date in rows:
            body += (f'<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>{mon}</strong></div>'
                     f'<div class="fomc-meeting__date col-xs-4">{date}</div></div>')
    return f"<html><body>{body}</body></html>".encode()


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
BOJ = boj_html([(2027, ["Jan. 21 (Thurs.), 22 (Fri.)", "Mar. 17 (Wed.), 18 (Thurs.)", "Apr. 30 (Thurs.), May 1 (Fri.)"])])
BOC = boc_html([("January 21, 2027", "Release: Business Outlook Survey", "10:30"),           # не решение
                 ("January 27, 2027", "Interest Rate Announcement and Monetary Policy Report", "09:45"),
                 ("March 3, 2027", "Interest Rate Announcement", "09:45"),
                 ("April 28, 2027", "Interest Rate Announcement and Monetary Policy Report", "09:45")])
RBA = rba_html([(2027, [("February", "8&ndash;9 February"), ("March", "22&ndash;23 March"),
                        ("April/May", "30 April&ndash;1 May"), ("June", "")]),
                (2028, [("February", "7&ndash;8 February"), ("March", "27&ndash;28 March")])])
SNB = snb_html([("07.01.2027", "09:30", "Summary of monetary policy discussion"),                # не решение
                ("11.02.2027", "09:30", "Monetary policy assessment of 11 February 2027 (press release)"),
                ("11.02.2027", "10:00", "Monetary policy assessment of 11 February 2027 (introductory remarks, news conference)"),
                ("18.03.2027", "09:30", "Monetary policy assessment of 18 March 2027 (press release)")])
FED = fed_html([(2026, [("December", "8-9*")]),
                (2027, [("January", "26-27"), ("February", "3 (notation vote)"), ("March", "16-17*"),
                        ("April/May", "30-1"), ("June", "8-9*")])])
PAGES = {
    "www.bls.gov": BLS, "apps.bea.gov": BEA, "www.census.gov": CENSUS, "www.ecb.europa.eu": ECB,
    "www.boj.or.jp": BOJ, "www.federalreserve.gov": FED,
    "www.bankofcanada.ca": BOC, "www.rba.gov.au": RBA, "www.snb.ch": SNB,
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
