"""Макро-глобус — отдельный модуль API (/api/macro).

Бесплатный (решение владельца 29.12.2026: Премиум на него не
распространяется). Для каждой страны — показатели и их тренд за последний
период, и по ним цвет страны на глобусе:
  cpi — инфляция, г/г, %: снижается — улучшение;
  une — безработица, %: снижается — улучшение;
  gdp — рост ВВП, г/г, %: ускоряется — улучшение;
  ip  — промышленное производство, г/г, %: ускоряется — улучшение;
  cli — опережающий индикатор ОЭСР: растёт — улучшение.
Источники — по порядку, у каждого показателя берётся первый со свежим
рядом (SRC_ORDER): ОЭСР (oecd), Евростат (estat), Всемирный банк (wb), МОТ
(ilo, только безработица).

Своя модель страны (правило владельца 30.12.2026: «сделать свою модель,
которая максимально точно описывает ситуацию в стране»), подробно — у
констант модели ниже. У каждого показателя две оценки от -1 до +1:
«уровень» (l) — где он относительно нормы страны, и «движение» (m) — куда
он сдвинулся за три месяца (у рядов без сезонной поправки — за год) против
обычного для этой страны сдвига. Блоки
(PILLARS: рост, занятость, цены) голосуют поровну; индекс страны 0–100
(50 — норма), отдельно — «сейчас» (только уровни) и «движение». Цвет — по
индексу: от GREEN — зелёный, до RED — красный, между — жёлтый (как в
правиле владельца 29.12.2026: зелёный — хорошо, красный — плохо, жёлтый —
между); меньше MIN_PILLARS блоков — серый (данных мало).

Показатель считается, только если он свежий: месячный — не старше
FRESH_M месяцев (Всемирный банк публикует с задержкой 5–6 месяцев), квартальный — не старше FRESH_Q месяцев от конца квартала.
Приложение не показывает того, чего не знает: старый ряд (у ОЭСР, например,
инфляция стран Европы обрывается на декабре 2025 — Евростат перешёл на
новую классификацию) — берётся следующий источник или показателя нет.

Права (проверено 30.12.2026, README «Макро-глобус»):
  - ОЭСР: данные — для любых целей, в том числе коммерческих, с указанием
    источника (с 1 июля 2024 года — CC BY 4.0), кроме данных, где есть
    сторонний владелец. Поэтому опросы доверия бизнеса и потребителей
    (BCICP, CCICP) убраны 30.12.2026: ОЭСР пересчитывает национальные опросы,
    часть которых принадлежит частным организациям (доверие потребителей
    США — индекс Мичиганского университета, его распространять без
    письменного согласия нельзя). Опережающий индикатор — собственный
    расчёт ОЭСР;
  - Евростат (copyright notice, проверено 31.12.2026): повторное
    использование, в том числе коммерческое, с указанием источника (код
    набора и дата получения — на экране); изменения — отмечены, Евростат за
    пересчёт не отвечает (на экране и в «Условиях»). Данные по странам вне
    ЕС, ЕАСТ и официальных кандидатов (США, Японии, Великобритании, Косово…)
    — только некоммерческие: их у Евростата не берём (ESTAT_OK);
  - Всемирный банк, Global Economic Monitor: CC BY 4.0 (каталог данных
    Всемирного банка; в метаданных показателей ограничений нет — по условиям
    банка они были бы там), подпись «The World Bank: Global Economic
    Monitor», одобрения не заявляем;
  - МОТ, ILOSTAT: с 3 мая 2023 года наборы данных — CC BY 4.0, кроме
    микроданных (страница МОТ «Rights and permissions», проверено
    31.12.2026); логотип МОТ — только с письменного разрешения, его нет;
  - МВФ не используется: коммерческое использование его данных — только с
    разрешения.
Источник назван у каждого показателя (поле «s») и на экране. Логотипов нет,
одобрения организаций не заявляем. Дата получения данных («at» ответа) —
когда скачан самый старый из наборов, давших показатели (Евростат просит
дату получения; копия с диска хранит свою).

Ряд после разрыва (пометка B у ОЭСР и МОТ, b у Евростата: новая методика
обследования) с прошлым не сравним — берётся только с разрыва; значения с
пометкой «ненадёжно» (U) — мимо.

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
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover — только для mypy, при запуске не выполняется
    from collections.abc import Callable

# Ответ живёт в кэше столько, с; ряды источников перечитываются раз в SRC_TTL, не
# ответил источник — снова через RETRY, а пока — прошлые ряды.
TTL = 1800.0
SRC_TTL = 12 * 3600.0
RETRY = 1800.0
# Бюджет одной сборки и предел на один запрос, с (ОЭСР и Евростат отвечают
# за 1–3 с, Всемирный банк — до 50 с, пока ответ не в его кэше).
BUDGET = 150.0
HOP = 60.0
# Сколько запрос без готового ответа ждёт сборку, с (как COLD_WAIT у страха
# и жадности и доминации; ревизия 31.12.2026: было 50 с — дольше таймаута
# nginx для /api/ в 30 с, человек получал 504). После перезапуска ответ
# сначала собирается из копии рядов на диске — без сети, за доли секунды.
COLD_WAIT = 8.0
MIN_LEFT = 0.2
LOG_MAX = 300
CHUNK = 65_536
# Предел ответа, байт (ОЭСР за 10 лет — до 1 МБ, Всемирный банк — до 6 МБ).
PAGE_MAX = 12 << 20
# Сколько месяцев истории просить: модель сравнивает с нормой страны за
# 10 лет; промышленность Всемирного банка — уровни: г/г считаем сами, нужен
# ещё год.
HISTORY_M = 120
HISTORY_IP = 132
# Свежесть: месяцев от последнего наблюдения до текущего месяца.
FRESH_M = 6
FRESH_Q = 9
# Тренд: предыдущее значение — не ближе LAG и не дальше LAG_MAX месяцев.
LAG = 3
LAG_MAX = 6
# Модель страны (правило владельца 30.12.2026: «своя модель, которая
# максимально точно описывает ситуацию в стране»). У каждого показателя — две оценки
# от -1 до +1:
#   уровень (l) — где значение относительно нормы страны: медианы за 10 лет
#     (у инфляции — цели её центрального банка, CPI_TARGETS, у опережающего
#     индикатора — 100), в
#     единицах обычного разброса страны (MAD × 1.4826 ≈ ст. отклонение,
#     устойчиво к выбросам вроде 2020 года);
#   движение (m) — изменение за три месяца в единицах обычного трёхмесячного
#     изменения этой же страны.
# Знак — по тому, что для экономики лучше. Оценка показателя — среднее двух;
# блок — среднее своих показателей; индекс страны — среднее блоков,
# 0–100 (50 — норма). Деление на 2 разброса: «на два обычных отклонения лучше
# нормы» — уже +1, дальше не растёт (одна дикая цифра не решает за всю страну).
CPI_TARGET = 2.0
# Цель по инфляции — своя у каждого центрального банка (ревизия методики
# 31.12.2026: у Индии цель 4 %, и 4 % для неё — норма, а не «вдвое выше»).
# Середина объявленного коридора; цели — открытые факты (сайты центральных
# банков), по состоянию на конец 2026 года; пересматривать раз в год. Страны,
# которых нет в списке (еврозона, США, Великобритания, Япония, Канада, Швеция,
# Норвегия, Новая Зеландия, Корея, Израиль, Чехия, Перу, Таиланд, Китай…, а
# также без цели или с неизвестной целью), — CPI_TARGET.
CPI_TARGETS: dict[str, float] = {
    "CHE": 1.0,                                                      # 0–2 %
    "AUS": 2.5, "ISL": 2.5, "POL": 2.5, "ROU": 2.5, "IDN": 2.5,
    "HUN": 3.0, "MEX": 3.0, "BRA": 3.0, "CHL": 3.0, "COL": 3.0, "PHL": 3.0, "CRI": 3.0, "GEO": 3.0,
    "SRB": 3.0, "ALB": 3.0, "ZAF": 3.0,
    "PRY": 3.5, "IND": 4.0, "RUS": 4.0, "GTM": 4.0, "DOM": 4.0, "URY": 4.5, "BWA": 4.5,
    "TUR": 5.0, "UKR": 5.0, "KAZ": 5.0, "MDA": 5.0, "KEN": 5.0, "UGA": 5.0, "JAM": 5.0, "LKA": 5.0,
    "MNG": 6.0, "PAK": 6.0, "EGY": 7.0, "ZMB": 7.0, "GHA": 8.0,
}
CPI_BAND = 3.0          # инфляция на 3 п. п. от цели — уровень -1
CLI_BAND = 2.0          # опережающий индикатор на 2 пункта от 100 — ±1
SCALE_FLOOR = {"cpi": 0.5, "une": 0.3, "gdp": 0.5, "ip": 1.0, "cli": 0.3}
MOVE_FLOOR = {"cpi": 0.2, "une": 0.1, "gdp": 0.3, "ip": 1.0, "cli": 0.2}
# Меньше этого точек — нормы страны не знаем (уровень по медиане не считаем).
NORM_MIN = 24
# Движение от этого (половина обычного) — «улучшается» / «ухудшается».
MOVE_SIGN = 0.25
# Цвет по индексу: от GREEN — зелёный, до RED — красный, между — жёлтый.
GREEN = 60
RED = 40
# Правило владельца 30.12.2026 («делай как считаем нужным»): голосуют блоки,
# внутри блока показатели — поровну. Блок настроений (опросы доверия) убран в
# тот же день — у части опросов сторонний владелец (см. «Права» выше).
# Промышленность (ip) — в блоке роста: месячная и есть у стран без ВВП.
PILLARS: dict[str, tuple[str, ...]] = {
    "growth": ("gdp", "ip", "cli"), "labor": ("une",), "prices": ("cpi",),
}
# Меньше этого блоков с трендом — цвета нет (два из трёх).
MIN_PILLARS = 2
# Норма опережающего индикатора ОЭСР (долгосрочный тренд = 100).
CLI_NORM = 100.0

OECD = "https://sdmx.oecd.org/public/rest/data/"
# Опережающий индикатор ОЭСР (только он: опросы доверия — см. «Права»).
CLI_URL = OECD + "OECD.SDD.STES,DSD_STES@DF_CLI,/.M.LI.IX._Z.AA.IX._Z.H"
# Инфляция, г/г: месячная и квартальная (у Австралии и Новой Зеландии — только квартальная).
CPI_URL = OECD + "OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,/.M+Q.N.CPI.PA._T.N.GY"
UNE_URL = OECD + "OECD.SDD.TPS,DSD_LFS@DF_IALFS_UNE_M,/.UNE_LF_M.PT_LF_SUB._Z.Y._T.Y_GE15._Z.M"
GDP_URL = OECD + "OECD.SDD.NAD,DSD_NAMAIN1@DF_QNA_EXPENDITURE_GROWTH_OECD,/Q.Y..S1.S1.B1GQ._Z._Z._Z.PC.L.GY.T0102"
ESTAT = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
# Инфляция HICP, г/г (с 2026 — классификация ECOICOP 2, набор prc_hicp_minr).
E_CPI_URL = ESTAT + "prc_hicp_minr?format=JSON&lang=EN&unit=RCH_A&coicop18=TOTAL"
E_UNE_URL = ESTAT + "une_rt_m?format=JSON&lang=EN&s_adj=SA&age=TOTAL&sex=T&unit=PC_ACT"
E_GDP_URL = ESTAT + "namq_10_gdp?format=JSON&lang=EN&unit=CLV_PCH_SM&s_adj=SCA&na_item=B1GQ"
WB = "https://api.worldbank.org/v2/country/all/indicator/"
# Global Economic Monitor (source=15): инфляция г/г, безработица, промышленность и ВВП (уровни).
W_CPI_URL = WB + "CPTOTSAXNZGY?source=15&format=json&per_page=32000"
W_UNE_URL = WB + "UNEMPSA_?source=15&format=json&per_page=32000"
W_IP_URL = WB + "IPTOTSAKD?source=15&format=json&per_page=32000"
# ВВП в постоянных долларах 2010 года, квартальный, сезонно сглаженный (уровень):
# рост г/г считаем сами. Даёт блок роста странам, где ВВП нет у ОЭСР и
# Евростата (Казахстан, Кения, Нигерия, Украина, Марокко…). Показатели GEM с
# пометкой «по данным МВФ» (экспорт, импорт, курсы, фондовые рынки, NEER,
# REER) не берём: МВФ коммерческое использование разрешает только письменно.
W_GDP_URL = WB + "NYGDPMKTPSAKD?source=15&format=json&per_page=32000"

# МОТ, ILOSTAT: безработица по стандарту МОТ (обследования рабочей силы).
# Права (страница «Rights and permissions» МОТ, на неё ведёт сам API ILOSTAT;
# проверено 31.12.2026): с 3 мая 2023 года базы и наборы данных — CC BY 4.0
# (кроме микроданных); логотип МОТ — только с письменного разрешения, его нет.
# Ряд без сезонной поправки (сглаженный UNE_DEA1 есть почти только у стран
# ОЭСР) — поэтому его движение — к тому же месяцу или кварталу год назад
# (YOY_SOURCES), иначе сезон выглядел бы трендом. Источник — последний по
# порядку: только заполняет пробелы (Боливия, Доминикана, Аргентина…).
ILO = "https://rplumber.ilo.org/data/indicator/"
I_UNE_URL = ILO + "?id=UNE_DEAP_SEX_AGE_RT_{f}&sex=SEX_T&classif1=AGE_YTHADULT_YGE15&format=.csv"

HOSTS = frozenset({"sdmx.oecd.org", "ec.europa.eu", "api.worldbank.org", "rplumber.ilo.org"})
SCHEMES = frozenset({"https"})
UA = "wallet-tracker/1.0"
# Источники по порядку: у показателя берётся первый со свежим рядом.
SRC_ORDER = ("oecd", "estat", "wb", "ilo")
# Источники без сезонной поправки: движение — за год (тот же месяц/квартал).
YOY_SOURCES = frozenset({"ilo"})
YOY_LAG = 12
# У рядов без сезонной поправки норма — своя у каждого месяца (квартала):
# безработица в Сербии в I квартале на 1,2 п. п. выше, чем в среднем за год,
# и это не «хуже нормы» (ревизия 31.12.2026). Меньше SEASON_MIN лет этого
# месяца в истории — нормы нет.
SEASON_MIN = 4
# Пометки наблюдений: разрыв ряда (новая методика) и «ненадёжно».
BREAK = frozenset({"B", "b"})
UNRELIABLE = "U"

# ISO 3166-1: alpha-3 → alpha-2 для всех стран (и Косово — XKX/XK, как у
# Евростата и Всемирного банка). Сервер принимает только эти коды —
# агрегаты (OECD, G20, EU27, EAP…) не страны и отбрасываются.
# ISO — сгенерировано tools/build-globe.py, руками не править
ISO_PAIRS = (
    "ABWAW AFGAF AGOAO AIAAI ALAAX ALBAL ANDAD AREAE ARGAR ARMAM ASMAS ATAAQ ATFTF ATGAG AUSAU AUTAT "
    "AZEAZ BDIBI BELBE BENBJ BESBQ BFABF BGDBD BGRBG BHRBH BHSBS BIHBA BLMBL BLRBY BLZBZ BMUBM BOLBO "
    "BRABR BRBBB BRNBN BTNBT BVTBV BWABW CAFCF CANCA CCKCC CHECH CHLCL CHNCN CIVCI CMRCM CODCD COGCG "
    "COKCK COLCO COMKM CPVCV CRICR CUBCU CUWCW CXRCX CYMKY CYPCY CZECZ DEUDE DJIDJ DMADM DNKDK DOMDO "
    "DZADZ ECUEC EGYEG ERIER ESHEH ESPES ESTEE ETHET FINFI FJIFJ FLKFK FRAFR FROFO FSMFM GABGA GBRGB "
    "GEOGE GGYGG GHAGH GIBGI GINGN GLPGP GMBGM GNBGW GNQGQ GRCGR GRDGD GRLGL GTMGT GUFGF GUMGU GUYGY "
    "HKGHK HMDHM HNDHN HRVHR HTIHT HUNHU IDNID IMNIM INDIN IOTIO IRLIE IRNIR IRQIQ ISLIS ISRIL ITAIT "
    "JAMJM JEYJE JORJO JPNJP KAZKZ KENKE KGZKG KHMKH KIRKI KNAKN KORKR KWTKW LAOLA LBNLB LBRLR LBYLY "
    "LCALC LIELI LKALK LSOLS LTULT LUXLU LVALV MACMO MAFMF MARMA MCOMC MDAMD MDGMG MDVMV MEXMX MHLMH "
    "MKDMK MLIML MLTMT MMRMM MNEME MNGMN MNPMP MOZMZ MRTMR MSRMS MTQMQ MUSMU MWIMW MYSMY MYTYT NAMNA "
    "NCLNC NERNE NFKNF NGANG NICNI NIUNU NLDNL NORNO NPLNP NRUNR NZLNZ OMNOM PAKPK PANPA PCNPN PERPE "
    "PHLPH PLWPW PNGPG POLPL PRIPR PRKKP PRTPT PRYPY PSEPS PYFPF QATQA REURE ROURO RUSRU RWARW SAUSA "
    "SDNSD SENSN SGPSG SGSGS SHNSH SJMSJ SLBSB SLESL SLVSV SMRSM SOMSO SPMPM SRBRS SSDSS STPST SURSR "
    "SVKSK SVNSI SWESE SWZSZ SXMSX SYCSC SYRSY TCATC TCDTD TGOTG THATH TJKTJ TKLTK TKMTM TLSTL TONTO "
    "TTOTT TUNTN TURTR TUVTV TWNTW TZATZ UGAUG UKRUA UMIUM URYUY USAUS UZBUZ VATVA VCTVC VENVE VGBVG "
    "VIRVI VNMVN VUTVU WLFWF WSMWS XKXXK YEMYE ZAFZA ZMBZM ZWEZW "
)
# конец ISO
A2 = {p[:3]: p[3:] for p in ISO_PAIRS.split()}
COUNTRIES = frozenset(A2)
# Евростат пишет страны двумя буквами, Грецию — EL, Великобританию — UK.
FROM_A2 = {**{a2: a3 for a3, a2 in A2.items()}, "EL": "GRC", "UK": "GBR"}
# Условия Евростата (copyright notice, проверено 31.12.2026): коммерческое
# использование — только данных по странам ЕС, ЕАСТ и официальным
# кандидатам в ЕС; по остальным — некоммерческое, и мы их не берём.
ESTAT_OK = frozenset({
    # ЕС
    "AUT", "BEL", "BGR", "HRV", "CYP", "CZE", "DNK", "EST", "FIN", "FRA", "DEU", "GRC", "HUN", "IRL",
    "ITA", "LVA", "LTU", "LUX", "MLT", "NLD", "POL", "PRT", "ROU", "SVK", "SVN", "ESP", "SWE",
    # ЕАСТ
    "ISL", "LIE", "NOR", "CHE",
    # официальные кандидаты (Косово — только «потенциальный»: не берём)
    "ALB", "BIH", "GEO", "MDA", "MNE", "MKD", "SRB", "TUR", "UKR",
})
# Показатель → улучшение, когда он снижается (-1) или растёт (+1), у инфляции —
# 0: лучше — ближе к цели CPI_TARGET (gain, level); правдоподобные пределы.
IND: dict[str, tuple[int, float, float]] = {
    "cpi": (0, -50.0, 1000.0), "une": (-1, 0.0, 60.0), "gdp": (1, -50.0, 50.0),
    "ip": (1, -60.0, 60.0), "cli": (1, 50.0, 150.0),
}
# Уровни Всемирного банка (промышленность, ВВП — в постоянных долларах): положительные.
LEVEL = (1e-6, 1e15)
PERIOD = re.compile(r"(\d{4})-(?:(0[1-9]|1[0-2])|Q([1-4]))", re.ASCII)
WB_PERIOD = re.compile(r"(\d{4})(?:M(0[1-9]|1[0-2])|Q([1-4]))")  # цифры ASCII проверит month_of
SAVED = "macro_src.json"

Ev = dict[str, Any]
# Ряд: (страна, показатель, частота «M»/«Q», источник) → {месяц: значение};
# месяц — год × 12 + номер месяца − 1 (у квартала — последний месяц квартала).
Series = dict[tuple[str, str, str, str], dict[int, float]]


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
    # Ряды каждого набора: (monotonic, когда спросить снова; ряды; когда
    # скачаны — время Unix, для даты получения на экране).
    src: dict[str, tuple[float, Series, int]] = field(default_factory=dict)
    # Где держать копию рядов (set_cache_dir); копия уже читалась.
    dir: str | None = None
    loaded: bool = False
    job: threading.Thread | None = None
    # Будит ждущих первый ответ: ответ появился (хоть из копии) или сборка кончилась.
    wake: threading.Event = field(default_factory=threading.Event)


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


def _put(out: Series, area: object, ind: str, when: tuple[int, str] | None, raw: object, src: str,  # noqa: PLR0913 — одно наблюдение целиком
         lim: tuple[float, float] | None = None) -> tuple[str, str, str, str] | None:
    """Одно наблюдение в ряды: только наша страна, годный период и число в
    пределах показателя или lim (NaN и бесконечность не проходят сравнение).
    Взято — ключ ряда, иначе None."""
    if not isinstance(area, str) or area not in COUNTRIES or when is None:
        return None
    try:
        v = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    lo, hi = lim or IND[ind][1:]
    if not lo <= v <= hi:
        return None
    key = (area, ind, when[1], src)
    out.setdefault(key, {})[when[0]] = v
    return key


def _mark(breaks: dict[tuple[str, str, str, str], int], key: tuple[str, str, str, str] | None,
          when: tuple[int, str] | None, status: object) -> None:
    """Пометка разрыва у взятого наблюдения: запомнить месяц последнего разрыва ряда."""
    if key and when and isinstance(status, str) and status in BREAK:
        breaks[key] = max(breaks.get(key, when[0]), when[0])


def _cut(out: Series, breaks: dict[tuple[str, str, str, str], int]) -> Series:
    """Ряд после разрыва — только с разрыва: до него другая методика."""
    for key, at in breaks.items():
        out[key] = {m: v for m, v in out[key].items() if m >= at}
    return out


def parse_oecd(raw: bytes | None, ind: str) -> Series:
    """CSV ОЭСР → ряды показателя ind. Строка не того вида отбрасывается,
    «ненадёжное» (U) — тоже; ряд после разрыва (B) — с разрыва."""
    out: Series = {}
    try:
        rows = list(csv.DictReader(io.StringIO((raw or b"").decode("utf-8"))))
    except (UnicodeDecodeError, csv.Error):
        return out
    breaks: dict[tuple[str, str, str, str], int] = {}
    for r in rows:
        if (ind == "cli" and r.get("MEASURE") != "LI") or r.get("OBS_STATUS") == UNRELIABLE:
            continue
        when = month_of(r.get("TIME_PERIOD") or "")
        _mark(breaks, _put(out, r.get("REF_AREA"), ind, when, r.get("OBS_VALUE"), "oecd"), when, r.get("OBS_STATUS"))
    return _cut(out, breaks)


def parse_estat(raw: bytes | None, ind: str) -> Series:
    """JSON-stat 2.0 Евростата → ряды. Значения лежат плоско: номер — по
    измерениям ответа (у каждого измерения запроса одно значение, кроме geo
    и time). Ответ не того вида — пусто."""
    out: Series = {}
    d = _json(raw)
    try:
        ids, size, vals = d["id"], d["size"], d["value"]  # type: ignore[index]
        geo = d["dimension"]["geo"]["category"]["index"]  # type: ignore[index]
        tim = d["dimension"]["time"]["category"]["index"]  # type: ignore[index]
        gi, ti = ids.index("geo"), ids.index("time")
        if len(size) != len(ids) or not all(type(k) is int and k > 0 for k in size):
            return out
        stride = [1] * len(size)
        for k in range(len(size) - 2, -1, -1):
            stride[k] = stride[k + 1] * size[k + 1]
        geos = {int(v): k for k, v in geo.items()}
        times = {int(v): k for k, v in tim.items()}
        items = list(vals.items())
        status = d.get("status") or {}  # type: ignore[attr-defined]
        if not isinstance(status, dict):
            status = {}
    except (TypeError, KeyError, ValueError, AttributeError, IndexError):
        return out
    breaks: dict[tuple[str, str, str, str], int] = {}
    for key, v in items:
        n = int(key) if str(key).isascii() and str(key).isdigit() else -1
        # Номер вне набора не «заворачивается» на чужую страну.
        if not 0 <= n < stride[0] * size[0]:
            continue
        g, t = geos.get((n // stride[gi]) % size[gi]), times.get((n // stride[ti]) % size[ti])
        area = FROM_A2.get(g) if isinstance(g, str) else None
        if area in ESTAT_OK and isinstance(t, str):
            when = month_of(t)
            _mark(breaks, _put(out, area, ind, when, v, "estat"), when, status.get(key))
    return _cut(out, breaks)


def wb_month(period: str) -> tuple[int, str] | None:
    """«2026M07» / «2026Q3» (Всемирный банк, ILOSTAT) → как month_of."""
    m = WB_PERIOD.fullmatch(period)
    return month_of(f"{m.group(1)}-{m.group(2) or 'Q' + m.group(3)}") if m else None


def parse_wb(raw: bytes | None, ind: str, lim: tuple[float, float] | None = None) -> Series:
    """JSON Всемирного банка ([страница, строки]) → ряды. Страна — в
    country.id (ISO alpha-3; countryiso3code у этого набора пустой), дата —
    «2026M07». Всё — одной страницей (per_page больше числа строк)."""
    out: Series = {}
    d = _json(raw)
    rows = d[1] if isinstance(d, list) and len(d) == 2 and isinstance(d[1], list) else []
    # Строк больше, чем на странице (банк отдаёт не больше 32 000), — часть
    # стран не пришла: молча это не проходит.
    pages = d[0].get("pages") if rows and isinstance(d[0], dict) else None  # type: ignore[index]
    if pages not in (None, 1, "1"):
        _log(f"Всемирный банк, {ind}: страниц {str(pages)[:8]} — пришла только первая")
    for r in rows:
        if not isinstance(r, dict) or r.get("value") is None:
            continue
        when = wb_month(str(r.get("date") or ""))
        country = r.get("country")
        area = country.get("id") if isinstance(country, dict) else None
        _put(out, area, ind, when, r.get("value"), "wb", lim)
    return out


def parse_ilo(raw: bytes | None, ind: str) -> Series:
    """CSV ILOSTAT → ряды. Время «2026M06» / «2026Q2»; значение с пометкой
    «U» (ненадёжное) — мимо, ряд после разрыва «B» — с разрыва; агрегаты
    (регионы, мир) — не наши коды, мимо."""
    out: Series = {}
    try:
        rows = list(csv.DictReader(io.StringIO((raw or b"").decode("utf-8"))))
    except (UnicodeDecodeError, csv.Error):
        return out
    breaks: dict[tuple[str, str, str, str], int] = {}
    for r in rows:
        if r.get("obs_status") == UNRELIABLE:
            continue
        when = wb_month(r.get("time") or "")
        _mark(breaks, _put(out, r.get("ref_area"), ind, when, r.get("obs_value"), "ilo"), when, r.get("obs_status"))
    return _cut(out, breaks)


def yoy(levels: Series, ind: str) -> Series:
    """Уровни (промышленность, ВВП) → рост к тому же месяцу или кварталу год
    назад, %. Нет уровня год назад или он не положительный — месяца нет;
    рост вне пределов показателя ind — тоже."""
    out: Series = {}
    for key, ser in levels.items():
        got = {m: 100 * (v / ser[m - 12] - 1) for m, v in ser.items() if ser.get(m - 12, 0) > 0}
        got = {m: v for m, v in got.items() if IND[ind][1] <= v <= IND[ind][2]}
        if got:
            out[key] = got
    return out


def _json(raw: bytes | None) -> object:
    """JSON без NaN, бесконечностей и сверхглубокой вложенности; иначе None."""
    if not raw:
        return None
    try:
        return json.loads(raw, parse_constant=_reject)
    except (ValueError, RecursionError):
        return None


def _since(now: int, back: int, sep: str = "-") -> str:
    """Месяц на back месяцев раньше сейчас: «2025-10» (или «2025M10»)."""
    g = time.gmtime(now)
    m = g.tm_year * 12 + g.tm_mon - 1 - back
    return f"{m // 12}{sep}{m % 12 + 1:02d}"


def _quarter(now: int, back: int) -> str:
    g = time.gmtime(now)
    m = g.tm_year * 12 + g.tm_mon - 1 - back
    return f"{m // 12}-Q{m % 12 // 3 + 1}"


def _wb_dates(now: int, back: int) -> str:
    return f"&date={_since(now, back, 'M')}:{_since(now, 0, 'M')}"


def _wb_quarters(now: int, back: int) -> str:
    return f"&date={_quarter(now, back).replace('-', '')}:{_quarter(now, 0).replace('-', '')}"


# Набор → (адрес с параметрами по времени, разбор). Адрес собирается только
# из констант и сегодняшней даты — снаружи модуль ничего не принимает.
SOURCES: dict[str, tuple[Callable[[int], str], Callable[[bytes | None], Series]]] = {
    "oecd_cli": (lambda now: f"{CLI_URL}?startPeriod={_since(now, HISTORY_M)}&format=csv", lambda raw: parse_oecd(raw, "cli")),
    "oecd_cpi": (lambda now: f"{CPI_URL}?startPeriod={_since(now, HISTORY_M)}&format=csv", lambda raw: parse_oecd(raw, "cpi")),
    "oecd_une": (lambda now: f"{UNE_URL}?startPeriod={_since(now, HISTORY_M)}&format=csv", lambda raw: parse_oecd(raw, "une")),
    "oecd_gdp": (lambda now: f"{GDP_URL}?startPeriod={_since(now, HISTORY_M)}&format=csv", lambda raw: parse_oecd(raw, "gdp")),
    "estat_cpi": (lambda now: f"{E_CPI_URL}&sinceTimePeriod={_since(now, HISTORY_M)}", lambda raw: parse_estat(raw, "cpi")),
    "estat_une": (lambda now: f"{E_UNE_URL}&sinceTimePeriod={_since(now, HISTORY_M)}", lambda raw: parse_estat(raw, "une")),
    "estat_gdp": (lambda now: f"{E_GDP_URL}&sinceTimePeriod={_quarter(now, HISTORY_M)}", lambda raw: parse_estat(raw, "gdp")),
    "wb_cpi": (lambda now: W_CPI_URL + _wb_dates(now, HISTORY_M), lambda raw: parse_wb(raw, "cpi")),
    "wb_une": (lambda now: W_UNE_URL + _wb_dates(now, HISTORY_M), lambda raw: parse_wb(raw, "une")),
    "wb_ip": (lambda now: W_IP_URL + _wb_dates(now, HISTORY_IP), lambda raw: yoy(parse_wb(raw, "ip", LEVEL), "ip")),
    "wb_gdp": (lambda now: W_GDP_URL + _wb_quarters(now, HISTORY_IP), lambda raw: yoy(parse_wb(raw, "gdp", LEVEL), "gdp")),
    "ilo_une_m": (lambda now: I_UNE_URL.format(f="M") + f"&timefrom={_since(now, HISTORY_M)[:4]}", lambda raw: parse_ilo(raw, "une")),
    "ilo_une_q": (lambda now: I_UNE_URL.format(f="Q") + f"&timefrom={_since(now, HISTORY_M)[:4]}", lambda raw: parse_ilo(raw, "une")),
}
# Меньше этого рядов — ответ не тот (источник переделал набор), прошлое лучше
# (на 30.12.2026 в каждом наборе — от 17 до 160 рядов).
SOURCE_MIN = 10


def pair(series: dict[int, float], freq: str, now_month: int, lag: int = LAG,
         lag_max: int = LAG_MAX) -> tuple[int, int] | None:
    """(месяц последнего значения, месяц значения на lag–lag_max месяцев
    раньше). Старый ряд (не свежее FRESH_M / FRESH_Q) или без пары — None."""
    if not series:
        return None
    last = max(series)
    if now_month - last > (FRESH_Q if freq == "Q" else FRESH_M):
        return None
    prev = [m for m in series if last - lag_max <= m <= last - lag]
    if not prev:
        return None
    return last, max(prev)


def _r2(x: float) -> float:
    """Два знака; -0.0 — просто 0.0."""
    return round(x, 2) + 0.0


def _clip(x: float) -> float:
    return max(-1.0, min(1.0, x))


def spread(xs: list[float]) -> float:
    """Обычный разброс: медиана отклонений от медианы × 1.4826 (для
    нормального распределения — стандартное отклонение; выбросы вроде 2020
    года его почти не двигают)."""
    med = statistics.median(xs)
    return 1.4826 * statistics.median([abs(x - med) for x in xs])


def gain(ind: str, v: float, p: float, target: float = CPI_TARGET) -> float:
    """На сколько стало лучше от p к v: у инфляции — насколько ближе к цели
    страны (и снижение ниже цели — не улучшение), у остальных — по знаку из IND."""
    if ind == "cpi":
        return abs(p - target) - abs(v - target)
    return IND[ind][0] * (v - p)


def level(ind: str, v: float, hist: list[float], target: float = CPI_TARGET) -> tuple[float, float] | None:
    """(оценка уровня от -1 до +1, норма). Инфляция — от цели страны target,
    опережающий индикатор — от CLI_NORM, остальные — от медианы своей
    истории в обычных разбросах; истории меньше NORM_MIN точек — None."""
    if ind == "cpi":
        return _clip(1 - 2 * abs(v - target) / CPI_BAND), target
    if ind == "cli":
        return _clip((v - CLI_NORM) / CLI_BAND), CLI_NORM
    if len(hist) < NORM_MIN:
        return None
    norm = statistics.median(hist)
    return _clip(IND[ind][0] * (v - norm) / (2 * max(spread(hist), SCALE_FLOOR[ind]))), norm


def seasonal_level(ind: str, series: dict[int, float], last: int) -> tuple[float, float] | None:
    """Уровень ряда без сезонной поправки (МОТ): норма — своя у месяца
    (квартала) last: медиана всего ряда плюс обычный сдвиг этого месяца
    (медиана его значений минус медиана всего ряда), разброс — у ряда без
    сезонных сдвигов. Лет этого месяца в истории меньше SEASON_MIN — None."""
    slots: dict[int, list[float]] = {}
    for m, v in series.items():
        slots.setdefault(m % 12, []).append(v)
    med = statistics.median(series.values())
    shift = {k: statistics.median(vs) - med for k, vs in slots.items() if len(vs) >= SEASON_MIN}
    if last % 12 not in shift:
        return None
    adj = [v - shift[m % 12] for m, v in series.items() if m % 12 in shift]
    lv = level(ind, series[last] - shift[last % 12], adj)
    return None if lv is None else (lv[0], lv[1] + shift[last % 12])


def move(ind: str, series: dict[int, float], last: int, prev: int, target: float = CPI_TARGET,  # noqa: PLR0913 — ряд, пара, цель и шаг
         lag: int = LAG) -> float:
    """Оценка движения от -1 до +1: улучшение от prev к last против обычного
    улучшения этой страны за тот же шаг lag (не меньше MOVE_FLOOR)."""
    hist = [gain(ind, series[m], series[m - lag], target) for m in series if m - lag in series]
    usual = spread(hist) if len(hist) >= NORM_MIN else 0.0
    return _clip(gain(ind, series[last], series[prev], target) / (2 * max(usual, MOVE_FLOOR[ind])))


def direction(m: float) -> int:
    """+1 — улучшается, -1 — ухудшается, 0 — в пределах обычного шума."""
    if m >= MOVE_SIGN:
        return 1
    if m <= -MOVE_SIGN:
        return -1
    return 0


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def _index(inds: dict[str, Ev], parts: tuple[str, ...]) -> int | None:
    """Индекс 0–100 по оценкам parts («l», «m»): у показателя — среднее его
    оценок, у блока — среднее показателей, у страны — среднее блоков; блоков
    с оценкой меньше MIN_PILLARS — None."""
    pillars = []
    for members in PILLARS.values():
        got = [_mean(xs) for i in members if i in inds
               for xs in [[inds[i][k] for k in parts if k in inds[i]]] if xs]
        if got:
            pillars.append(_mean(got))
    if len(pillars) < MIN_PILLARS:
        return None
    # Половина — вверх (62.5 → 63), не к чётному, как у round().
    return int(50 + 50 * _mean(pillars) + 0.5)


def color(x: int | None) -> str:
    """Правило владельца 30.12.2026 («своя модель»): индекс от GREEN —
    «g», до RED — «r», между — «y»; индекса нет — «n» (данных мало)."""
    if x is None:
        return "n"
    if x >= GREEN:
        return "g"
    if x <= RED:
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


def indicator(area: str, ind: str, series: Series, now_month: int) -> Ev | None:
    """Показатель страны: первый источник по SRC_ORDER со свежим рядом
    (внутри — месячный, а нет свежего — квартальный), его тренд и оценки
    модели: «l» — уровень и «n» — норма (если известна), «m» — движение,
    «d» — направление, «s» — источник."""
    for src in SRC_ORDER:
        for freq in ("M", "Q"):
            ser = series.get((area, ind, freq, src), {})
            lag = YOY_LAG if src in YOY_SOURCES else LAG
            got = pair(ser, freq, now_month, lag, max(lag, LAG_MAX))
            if not got:
                continue
            last, prev = got
            t: Ev = {"v": _r2(ser[last]), "p": _r2(ser[prev]),
                     "at": period_of(last, freq), "pat": period_of(prev, freq)}
            target = CPI_TARGETS.get(area, CPI_TARGET)
            lv = (seasonal_level(ind, ser, last) if src in YOY_SOURCES
                  else level(ind, ser[last], list(ser.values()), target))
            if lv:
                t["l"], t["n"] = _r2(lv[0]), _r2(lv[1])
            t["m"] = _r2(move(ind, ser, last, prev, target, lag))
            t["d"] = direction(t["m"])
            t["s"] = src
            return t
    return None


def countries(series: Series, now: int) -> dict[str, Ev]:
    """Страна → {"c": цвет, "x": индекс 0–100, "xl": «сейчас» (только
    уровни), "xm": «движение» (только движение), "ph": фаза, "i":
    {показатель: …}}. Чего не знаем — того поля нет."""
    g = time.gmtime(now)
    now_month = g.tm_year * 12 + g.tm_mon - 1
    out: dict[str, Ev] = {}
    for area in sorted(COUNTRIES):
        inds = {ind: t for ind in IND if (t := indicator(area, ind, series, now_month))}
        if not inds:
            continue
        x = _index(inds, ("l", "m"))
        c: Ev = {"c": color(x), "i": inds}
        for key, val in (("x", x), ("xl", _index(inds, ("l",))), ("xm", _index(inds, ("m",)))):
            if val is not None:
                c[key] = val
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
    if len(parts) != 4 or parts[0] not in COUNTRIES or parts[1] not in IND or parts[2] not in ("M", "Q") \
            or parts[3] not in SRC_ORDER:
        return False
    _, lo, hi = IND[parts[1]]
    # «²» — тоже isdigit(), но не число для int(): только цифры ASCII.
    return (parts[3] != "estat" or parts[0] in ESTAT_OK) and all(
        isinstance(m, str) and m.isascii() and m.isdigit() and len(m) <= 6 and type(v) in (int, float)
        and lo <= v <= hi for m, v in vals.items())


def _load() -> None:
    """Копия рядов с диска — один раз после запуска: источник молчит, а глобус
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
            written = int(os.fstat(f.fileno()).st_mtime)
    except (OSError, ValueError, RecursionError):
        return
    if not isinstance(got, dict):
        return
    # Когда наборы скачаны — из копии (не из будущего); в копии старого вида
    # этого нет — время записи файла (не раньше скачивания).
    ats = got.get("_at")
    ats = ats if isinstance(ats, dict) else {}
    now = _now()
    with _lock:
        for name in SOURCES:
            part = got.get(name)
            if name in _st.src or not isinstance(part, dict) or not part:
                continue
            if all(_ok_series(k, v) for k, v in part.items()):
                ser = {(a, i, f, s): {int(m): float(v) for m, v in vals.items()}
                       for k, vals in part.items() for a, i, f, s in [k.split("|")]}
                at = ats.get(name)
                at = at if type(at) is int and 0 < at <= now else written
                # Спросить источник — сразу: копия могла устареть.
                _st.src[name] = (float("-inf"), ser, at)


def _reject(_: str) -> float:
    raise ValueError("не число")


def _save() -> None:
    with _lock:
        if not _st.dir:
            return
        # Ряды после записи в _st.src не меняются: снимок — под замком, а
        # 4 МБ JSON — уже без него (запросы /api/macro не ждут записи).
        snap = list(_st.src.items())
        path = os.path.join(_st.dir, SAVED)
    body = json.dumps({**{name: {"|".join(k): {str(m): v for m, v in vals.items()} for k, vals in ser.items()}
                          for name, (_, ser, _) in snap},
                       "_at": {name: at for name, (_, _, at) in snap}}, separators=(",", ":"))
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
    """Ряды всех наборов: устаревшие — перечитать; не ответил источник — прошлые."""
    _load()
    mono = time.monotonic()
    changed = False
    for name, (url, parse) in SOURCES.items():
        with _lock:
            due = _st.src.get(name, (float("-inf"), {}))[0]
        if mono < due:
            continue
        got = parse(_fetch(url(now), PAGE_MAX))
        with _lock:
            if len(got) >= SOURCE_MIN:
                _st.src[name] = (mono + SRC_TTL, got, now)
                changed = True
            else:
                _log(f"{name}: рядов нет ({len(got)}) — прошлые, снова через {RETRY / 60:.0f} мин")
                _, old, at = _st.src.get(name, (0.0, {}, now))
                _st.src[name] = (mono + RETRY, old, at)
    if changed:
        _save()
    return _stored()


def _stored() -> Series:
    """Все ряды, что уже есть в памяти (и в копии с диска), — без сети."""
    _load()
    out: Series = {}
    with _lock:
        for _, ser, _ in _st.src.values():
            out.update(ser)
    return out


def _fetched(got: dict[str, Ev], now: int) -> int:
    """Дата получения данных ответа: когда скачан самый старый из наборов, чьи
    ряды дали показатели (набор, что молчит неделю, не «молодеет» до сегодня)."""
    used = {(area, ind, "Q" if "Q" in t["at"] else "M", t["s"]) for area, c in got.items() for ind, t in c["i"].items()}
    with _lock:
        sets = list(_st.src.values())
    return min([at for _, ser, at in sets if any(k in ser for k in used)], default=now)


def build() -> Ev:
    """Ответ: {"ok": true, "at": время, "countries": {ISO3: страна (countries)}}."""
    now = _now()
    _dl.at = time.monotonic() + BUDGET
    try:
        series = _sources(now)
    finally:
        _dl.at = 0.0
    got = countries(series, now)
    return {"ok": True, "at": _fetched(got, now), "countries": got}


def _from_copy() -> None:
    """После перезапуска (выпуск — это перезапуск) ответа ещё нет: сначала —
    из копии рядов на диске, сразу, а сеть — следом в той же сборке. Ответ из
    копии помечен устаревшим: свежий заменит его, как только соберётся."""
    with _lock:
        if _st.hit is not None:
            return
    now = _now()
    got = countries(_stored(), now)
    at = _fetched(got, now)
    with _lock:
        if got and _st.hit is None:
            _st.hit = (time.monotonic() - TTL, {"ok": True, "at": at, "countries": got})
            _st.wake.set()


def _run() -> None:
    try:
        _from_copy()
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
        _st.wake.set()
    _busy.clear()


def data(wait: float = COLD_WAIT) -> Ev:
    """Ответ /api/macro. Свежий — из кэша; устаревший — сразу, а новый
    собирается в фоне одним потоком; первого ещё нет — ждём его не дольше wait."""
    with _lock:
        hit = _st.hit
        fresh = hit is not None and time.monotonic() - hit[0] < TTL
        job = _st.job
        if not fresh and job is None and not _busy.is_set():
            _busy.set()
            _st.wake = threading.Event()
            job = threading.Thread(target=_run, name="macro", daemon=True)
            _st.job = job
            try:
                job.start()
            except RuntimeError as e:
                # Поток не запустился (предел потоков) — не залипаем: следующий
                # запрос попробует снова, а пока — прошлый ответ или «нет данных».
                _log(f"сборка: поток не запустился ({type(e).__name__})")
                _st.job = job = None
                _busy.clear()
        wake = _st.wake
    if hit is None and job is not None:
        wake.wait(wait)
        with _lock:
            hit = _st.hit
    return hit[1] if hit else {"ok": False, "error": "no_data"}


def set_cache_dir(path: str | None) -> None:
    """Где держать копию рядов (None — нигде)."""
    with _lock:
        _st.dir = path
        _st.loaded = False
