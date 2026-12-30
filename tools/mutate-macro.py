"""Мутационная проверка макро-глобуса: python3 tools/mutate-macro.py

Как у календаря: портим код по одному месту (граница, знак, константа,
защита) и гоняем тесты. Убитая мутация — тесты заметили порчу; выжившая —
дыра в тестах. Файл после каждой мутации возвращается как был.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EQUIV: set[str] = set()
TS = [
    # Поворот к цели (ревизия 31.12.2026): готово — только когда близко и по широте.
    ("&& Math.abs(Math.max(-80, Math.min(80, target[1])) - nt) < TURN_DONE;", ";", "поворот: дождаться и широты"),
    ("const dt = Math.max(-80, Math.min(80, target[1])) - lat;", "const dt = target[1] - lat;", "поворот: широта — до ±80°"),
    ("const dl = wrap(target[0] - lon);", "const dl = target[0] - lon;", "поворот: коротким путём"),
    # Поиск страны словами (просьба владельца 31.12.2026).
    ('.normalize("NFD").replace(/\\p{M}/gu, "")', "", "поиск: без ударений"),
    ('.toLocaleLowerCase("en")', "", "поиск: без регистра"),
    ('.replace(/[\\s\\p{P}\\p{S}]+/gu, " ").trim()', '.trim()', "поиск: знаки — как пробел"),
    ("if (!q) return null;", "", "пустой поиск — ничего"),
    ("const r = rank * 2 + (known.has(code) ? 0 : 1);", "const r = rank * 2;", "поиск: страна с данными — раньше"),
    ("if (r < top || (r === top && len < shortest))", "if (r < top || (r === top && len <= shortest))", "поиск: равные — короче название"),
    ("if (r < top || (r === top && len < shortest))", "if (r <= top)", "поиск: лучшее совпадение"),
    ("if (q === foldName(code) || q === foldName(ISO2[code]!)) consider(code, 0, 0);", "", "поиск: коды ISO"),
    ("    if (n === q) consider(code, 0, n.length);\n", "", "поиск: точное совпадение — первое"),
    ("else if (n.startsWith(q)) consider(code, 1, n.length);", "", "поиск: начало названия"),
    ('else if (n.split(" ").some((w) => w.startsWith(q))) consider(code, 2, n.length);', "", "поиск: начало слова"),
    ("else if (q.length >= 2 && n.includes(q)) consider(code, 3, n.length);", "else if (n.includes(q)) consider(code, 3, n.length);",
     "поиск: кусок — от двух знаков"),
    ('const n = own(ISO2, code) && typeof name === "string" ? foldName(name) : "";', 'const n = foldName(String(name));',
     "поиск: только наши коды"),
    ('["GBR", "Англия"], ', "", "поиск: привычные названия"),
    ("return clampZoom(Math.max(FIT_MIN, r > 0 ? FIT_SHARE / r : ZOOM_MAX));", "return clampZoom(r > 0 ? FIT_SHARE / r : ZOOM_MAX);",
     "найденная: не меньше FIT_MIN"),
    ("return clampZoom(Math.max(FIT_MIN, r > 0 ? FIT_SHARE / r : ZOOM_MAX));", "return clampZoom(Math.max(FIT_MIN, FIT_SHARE / (r + 0.1)));",
     "найденная: по её размеру"),
    ("far = Math.max(far, Math.acos(Math.max(-1, Math.min(1, cos))));", "far = Math.max(far, Math.acos(Math.max(-1, Math.min(1, cos))) / 2);",
     "найденная: радиус по сфере"),
    ('pat >= at) return null;', 'pat > at) return null;', "предыдущий период — раньше последнего"),
    ("if (d !== -1 && d !== 0 && d !== 1) return null;", "", "тренд — из трёх"),
    ("Math.abs(v) <= VAL_MAX", "true", "число — в пределах"),
    ("if (!own(ISO2, code) ||", "if (", "страна — из списка"),
    ("!(COLORS as readonly string[]).includes(r[\"c\"])", "false", "цвет — из четырёх"),
    ("if (!key || !ind) return null;", "if (!key || !ind) continue;", "плохой показатель — без страны"),
    ("if (!Object.keys(i).length) return null;", "", "страна без показателей — нет"),
    ("raw[\"at\"] < T_MIN || raw[\"at\"] > T_MAX", "raw[\"at\"] < 0", "время ответа — правдоподобное"),
    ("out[c.c] += 1;", "out[c.c] = 1;", "легенда — счёт"),
    ("    if (typeof ph !== \"string\" || !(PHASES as readonly string[]).includes(ph)) return null;\n", "", "фаза — из четырёх"),
    ("    if (d === 1) up.push(k);\n    else if (d === -1) dn.push(k);", "    if (d === 1) up.push(k);\n    else dn.push(k);",
     "обычные колебания — не «ухудшается»"),
    ("if (others.length + 1 < RANK_MIN) return null;", "", "мало стран — не сравниваем"),
    ("others.filter((v) => v < mine.v).length", "others.filter((v) => v <= mine.v).length", "место — строго ниже"),
    ("c !== code && x.i[k]?.s === mine.s", "x.i[k]?.s === mine.s", "место — без самой страны"),
    ("c !== code && x.i[k]?.s === mine.s", "c !== code && x.i[k]", "место — только тот же источник"),
    # Правило владельца 30.12.2026 «своя модель»: оценки, норма, источник, индекс.
    ("typeof v === \"number\" && Math.abs(v) <= 1;", "typeof v === \"number\" && Math.abs(v) <= 2;", "оценка — от -1 до +1"),
    ("if (!isScore(m) || typeof s !== \"string\" || !(SOURCES as readonly string[]).includes(s)) return null;",
     "if (!isScore(m)) return null;", "источник — из списка"),
    ("if (l === undefined && n === undefined) return out;", "if (l === undefined || n === undefined) return out;",
     "уровень и норма — только вместе"),
    ("if (!isScore(l) || !isVal(n)) return null;", "if (!isScore(l)) return null;", "норма — число в пределах"),
    ("  if ((r[\"x\"] === undefined) !== (out.c === \"n\")) return null;\n", "", "индекс — ровно у цветных стран"),
    ("Number.isInteger(v) && (v as number) >= 0 && (v as number) <= 100", "typeof v === \"number\"", "индекс — целый, 0–100"),
    ("if (ind.l >= LEVEL_SIGN) return 1;", "if (ind.l > LEVEL_SIGN) return 1;", "ровно LEVEL_SIGN — лучше нормы"),
    ("if (ind.l <= -LEVEL_SIGN) return -1;", "if (ind.l < -LEVEL_SIGN) return -1;", "ровно -LEVEL_SIGN — хуже нормы"),
    ("Object.freeze(\n", "(\n", "таблица стран — неизменяемая"),
    ("const y = Math.cos(p0) * Math.sin(p) - Math.sin(p0)", "const y = Math.cos(p0) * Math.sin(p) + Math.sin(p0)", "проекция: наклон"),
    ("return { x, y, front: z >= 0 };", "return { x, y, front: true };", "задняя сторона не видна"),
    ("if (rho > 1) return null;", "", "вне круга — ничего"),
    ("if (d > Math.PI) d -= 2 * Math.PI;", "", "дуга — коротким путём"),
    ("if (back !== null) out.push(...limbArc(back, a));", "", "по краю — дугой"),
    ("if (back !== null && first !== null) out.push(...limbArc(back, first));", "", "замыкание — дугой"),
    ("  if (!seen) return null;\n", "", "контур целиком сзади — не рисуем"),
    ("if (ya > lat !== yb > lat &&", "if (ya > lat &&", "попадание в контур"),
    ("(b.length > a.length ? b : a)", "(b.length > a.length ? a : b)", "центр — по длинному контуру"),
    ("ring.length % 2 === 0 &&", "", "контур — пары чисел"),
    ("Number.isFinite(k) ? Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, k)) : ZOOM_MIN",
     "Number.isFinite(k) ? Math.min(ZOOM_MAX, k) : ZOOM_MIN", "масштаб — не меньше всего глобуса"),
    ("clampZoom(d0 > 0 ? (k0 * d) / d0 : k0)", "clampZoom((k0 * d) / d0)", "щипок без расстояния"),
    ("Math.exp(-deltaY * 0.0015)", "Math.exp(deltaY * 0.0015)", "колесо: вверх — приблизить"),
    ("Math.max(-80, Math.min(80, lat0 + dy * deg))", "lat0 + dy * deg", "широта центра — до ±80°"),
    ("wrap(lon0 - dx * deg)", "wrap(lon0 + dx * deg)", "глобус едет за пальцем"),
]
PY = [
    # Модель — правило владельца 30.12.2026 «своя модель».
    ("return 1.4826 * statistics.median(", "return statistics.median(", "разброс — ×1.4826"),
    ("    med = statistics.median(xs)\n", "    med = statistics.mean(xs)\n", "разброс — от медианы"),
    ("return abs(p - target) - abs(v - target)", "return p - v", "инфляция — к цели, а не просто вниз"),
    ("            target = CPI_TARGETS.get(area, CPI_TARGET)\n", "            target = CPI_TARGET\n", "цель инфляции — своя у страны"),
    ("gain(ind, series[m], series[m - lag], target)", "gain(ind, series[m], series[m - lag])", "обычные колебания — от цели страны"),
    ('    "PRY": 3.5, "IND": 4.0,', '    "PRY": 3.5, "IND": 2.0,', "цель Индии — 4 %"),
    ("return IND[ind][0] * (v - p)", "return v - p", "движение: знак показателя"),
    ("return _clip(1 - 2 * abs(v - target) / CPI_BAND), target", "return _clip(1 - 2 * (v - target) / CPI_BAND), target",
     "инфляция ниже цели — тоже хуже"),
    ("return _clip((v - CLI_NORM) / CLI_BAND), CLI_NORM", "return _clip((v - CLI_NORM) / CLI_BAND / 2), CLI_NORM", "индикатор: ±2 пункта — ±1"),
    ("    if len(hist) < NORM_MIN:\n        return None\n", "", "короткая история — нормы нет"),
    ("norm = statistics.median(hist)", "norm = statistics.mean(hist)", "норма — медиана"),
    ("(2 * max(spread(hist), SCALE_FLOOR[ind]))", "(2 * spread(hist))", "разброс уровня — не меньше SCALE_FLOOR"),
    ("_clip(IND[ind][0] * (v - norm)", "_clip((v - norm)", "уровень: знак показателя"),
    ("usual = spread(hist) if len(hist) >= NORM_MIN else 0.0", "usual = spread(hist) if hist else 0.0", "короткая история — только MOVE_FLOOR"),
    ("(2 * max(usual, MOVE_FLOOR[ind]))", "(2 * usual)", "движение — не меньше MOVE_FLOOR"),
    ("series[m - lag], target) for m in series if m - lag in series]", "series[m - 1], target) for m in series if m - 1 in series]",
     "обычные колебания — за тот же шаг"),
    ("series[m - lag], target) for m in series if m - lag in series]", "series[m - LAG], target) for m in series if m - LAG in series]",
     "МОТ: обычные колебания — тоже за год"),
    ("    if m >= MOVE_SIGN:\n", "    if m > MOVE_SIGN:\n", "ровно MOVE_SIGN — уже улучшается"),
    ("    if m <= -MOVE_SIGN:\n", "    if m < -MOVE_SIGN:\n", "ровно -MOVE_SIGN — уже ухудшается"),
    ("    if len(pillars) < MIN_PILLARS:\n", "    if len(pillars) < 1:\n", "меньше двух блоков — индекса нет"),
    ("return int(50 + 50 * _mean(pillars) + 0.5)", "return round(50 + 50 * _mean(pillars))", "половина — вверх"),
    ("            pillars.append(_mean(got))", "            pillars.extend(got)", "блоки — поровну"),
    ("    if x >= GREEN:\n", "    if x > GREEN:\n", "ровно 60 — зелёный"),
    ("    if x <= RED:\n", "    if x < RED:\n", "ровно 40 — красный"),
    ('"growth": ("gdp", "ip", "cli"), "labor": ("une",), "prices": ("cpi",),',
     '"growth": ("gdp", "ip"), "lead": ("cli",), "labor": ("une",), "prices": ("cpi",),', "индикатор — в блоке роста"),
    ('x = _index(inds, ("l", "m"))', 'x = _index(inds, ("m",))', "индекс — обе половины"),
    ('("xl", _index(inds, ("l",))), ("xm", _index(inds, ("m",)))', '("xl", _index(inds, ("m",))), ("xm", _index(inds, ("l",)))',
     "«сейчас» — уровни, «движение» — движение"),
    ("            if val is not None:\n                c[key] = val\n", "            c[key] = val\n", "нет индекса — нет поля"),
    ("else level(ind, ser[last], list(ser.values()), target))", "else level(ind, ser[prev], list(ser.values()), target))", "уровень — по последнему"),
    ('t["m"] = _r2(move(ind, ser, last, prev, target, lag))', 't["m"] = _r2(move(ind, ser, prev, last, target, lag))', "движение — от прошлого к последнему"),
    ('t["m"] = _r2(move(ind, ser, last, prev, target, lag))', 't["m"] = _r2(move(ind, ser, last, prev, target))', "МОТ: движение — с шагом год"),
    ('t["d"] = direction(t["m"])', 't["d"] = direction(t["m"] / 2)', "направление — по движению"),
    ("return round(x, 2) + 0.0", "return round(x, 2)", "-0.0 — просто 0"),
    # Фаза — методика ОЭСР.
    ("        return \"up\" if delta > 0 else \"slow\"", "        return \"up\"", "выше нормы и падает — замедление"),
    ("    return \"rec\" if delta > 0 else \"down\"", "    return \"down\"", "ниже нормы и растёт — восстановление"),
    ("    if cli[\"v\"] >= CLI_NORM:", "    if cli[\"v\"] > CLI_NORM:", "ровно норма — выше"),
    ("    if delta == 0:\n        return None\n", "", "не сдвинулся — фазы нет"),
    ("        if ph:\n            c[\"ph\"] = ph\n", "        c[\"ph\"] = ph\n", "нет фазы — нет поля"),
    ('ph = phase(inds.get("cli"))', 'ph = phase(inds.get("gdp"))', "фаза — по опережающему индикатору"),
    # Источники и ряды.
    ('SRC_ORDER = ("oecd", "estat", "wb", "ilo")', 'SRC_ORDER = ("estat", "oecd", "wb", "ilo")', "ОЭСР — первая"),
    ('SRC_ORDER = ("oecd", "estat", "wb", "ilo")', 'SRC_ORDER = ("oecd", "estat", "ilo", "wb")', "МОТ — последний: только пробелы"),
    ('for freq in ("M", "Q"):', 'for freq in ("Q", "M"):', "месячный ряд — раньше квартального"),
    ('"une": (-1, 0.0, 60.0)', '"une": (-1, -60.0, 60.0)', "безработица — не минус"),
    ("if now_month - last > (FRESH_Q if freq == \"Q\" else FRESH_M):", "if False:", "старый ряд — не считается"),
    ("(FRESH_Q if freq == \"Q\" else FRESH_M)", "FRESH_M", "квартальный — свежесть квартала"),
    ("FRESH_M = 6\n", "FRESH_M = 5\n", "свежесть — 6 месяцев (Всемирный банк)"),
    ("prev = [m for m in series if last - lag_max <= m <= last - lag]", "prev = [m for m in series if m < last]",
     "тренд — за три месяца"),
    ("prev = [m for m in series if last - lag_max <= m <= last - lag]", "prev = [m for m in series if m <= last - lag]",
     "тренд — не дальше LAG_MAX"),
    ("    return last, max(prev)", "    return last, min(prev)", "ближайшее раньше"),
    ("or area not in COUNTRIES or when is None:", "or when is None:", "только наши страны"),
    ("    if not lo <= v <= hi:\n        return None\n", "", "число — правдоподобное"),
    ("lo, hi = lim or IND[ind][1:]", "lo, hi = IND[ind][1:]", "уровни промышленности — свои пределы"),
    ('if (ind == "cli" and r.get("MEASURE") != "LI") or', "if False or", "индикатор — только LI"),
    ("if not 0 <= n < stride[0] * size[0]:", "if not 0 <= n:", "Евростат: номер — внутри набора"),
    ("stride[k] = stride[k + 1] * size[k + 1]", "stride[k] = size[k + 1]", "Евростат: шаг измерения"),
    ('"EL": "GRC", "UK": "GBR"}', '"UK": "GBR"}', "Евростат: Греция — EL"),
    ('area = country.get("id") if isinstance(country, dict) else None', 'area = r.get("countryiso3code")',
     "Всемирный банк: код — в country.id"),
    ("100 * (v / ser[m - 12] - 1)", "100 * (v / ser[m - 12])", "рост г/г — в процентах"),
    ('        got = {m: v for m, v in got.items() if IND[ind][1] <= v <= IND[ind][2]}\n', "", "рост г/г — правдоподобный"),
    ('if IND[ind][1] <= v <= IND[ind][2]}', 'if IND["ip"][1] <= v <= IND["ip"][2]}', "рост г/г — пределы своего показателя"),
    ("{m.group(2) or 'Q' + m.group(3)}", "{m.group(2)}", "Всемирный банк: квартал «2026Q3»"),
    ("            lag = YOY_LAG if src in YOY_SOURCES else LAG\n", "            lag = LAG\n", "МОТ без сезонной поправки — за год"),
    ("got = pair(ser, freq, now_month, lag, max(lag, LAG_MAX))", "got = pair(ser, freq, now_month, lag)", "МОТ: пара — ровно год назад"),
    ('        if r.get("obs_status") == UNRELIABLE:\n            continue\n', "", "МОТ: ненадёжное «U» — мимо"),
    ('_put(out, r.get("ref_area"), ind, when, r.get("obs_value"), "ilo")', '_put(out, r.get("ref_area"), ind, when, r.get("obs_value"), "wb")',
     "МОТ: источник — ilo"),
    ('"(\\d{4})-(?:(0[1-9]|1[0-2])|Q([1-4]))", re.ASCII)', '"(\\d{4})-(?:(0[1-9]|1[0-2])|Q([1-4]))")', "период — цифры ASCII (и у банка, и у МОТ)"),
    ('lambda raw: yoy(parse_wb(raw, "gdp", LEVEL), "gdp")', 'lambda raw: parse_wb(raw, "gdp", LEVEL)', "ВВП банка — рост из уровней"),
    # Ревизия данных 31.12.2026: разрывы рядов, «ненадёжно», сезонная норма МОТ.
    ("out[key] = {m: v for m, v in out[key].items() if m >= at}", "out[key] = {m: v for m, v in out[key].items() if m > at}",
     "разрыв: ряд — с самого разрыва"),
    ("breaks[key] = max(breaks.get(key, when[0]), when[0])", "breaks[key] = min(breaks.get(key, when[0]), when[0])",
     "разрыв: с последнего разрыва"),
    ("    if key and when and isinstance(status, str) and status in BREAK:\n", '    if key and when and status == "B":\n', "разрыв: и «b» Евростата"),
    ("    if key and when and isinstance(status, str) and status in BREAK:\n", "    if key and when and status in BREAK:\n",
     "разрыв: пометка — строка (подменённый ответ не роняет разбор)"),
    (' or r.get("OBS_STATUS") == UNRELIABLE:', ":", "ОЭСР: «ненадёжно» — мимо"),
    ("            when = month_of(t)\n            _mark(breaks, _put(out, area, ind, when, v, \"estat\"), when, status.get(key))",
     "            _put(out, area, ind, month_of(t), v, \"estat\")", "Евростат: разрывы из status"),
    ("        if not isinstance(status, dict):\n            status = {}\n", "", "Евростат: status не того вида — без пометок"),
    ("shift = {k: statistics.median(vs) - med for k, vs in slots.items() if len(vs) >= SEASON_MIN}",
     "shift = {k: statistics.median(vs) - med for k, vs in slots.items()}", "сезон: не меньше SEASON_MIN лет месяца"),
    ("SEASON_MIN = 4\n", "SEASON_MIN = 5\n", "сезон: четыре года"),
    ("return None if lv is None else (lv[0], lv[1] + shift[last % 12])", "return None if lv is None else (lv[0], lv[1])",
     "сезон: норма — своя у месяца"),
    ("lv = level(ind, series[last] - shift[last % 12], adj)", "lv = level(ind, series[last], adj)", "сезон: последнее — без сдвига месяца"),
    ("lv = (seasonal_level(ind, ser, last) if src in YOY_SOURCES\n", "lv = (None if src in YOY_SOURCES\n",
     "МОТ: уровень — по сезонной норме"),
    # Дата получения данных (Евростат просит её) — честная.
    ("return min([at for _, ser, at in sets if any(k in ser for k in used)], default=now)",
     "return min([at for _, ser, at in sets], default=now)", "дата: только наборы, давшие показатели"),
    ("return min([at for _, ser, at in sets if any(k in ser for k in used)], default=now)",
     "return max([at for _, ser, at in sets if any(k in ser for k in used)], default=now)", "дата: самый старый набор"),
    ('    return {"ok": True, "at": _fetched(got, now), "countries": got}', '    return {"ok": True, "at": now, "countries": got}',
     "дата ответа — когда скачаны данные"),
    ('                _st.src[name] = (mono + RETRY, old, at)', '                _st.src[name] = (mono + RETRY, old, now)',
     "молчит набор — дата не молодеет"),
    ("at = at if type(at) is int and 0 < at <= now else written", "at = at if isinstance(at, int) and 0 < at else written",
     "копия: дата — число и не из будущего"),
    ('                       "_at": {name: at for name, (_, _, at) in snap}}', '                       }', "копия: дата получения сохраняется"),
    ("    at = _fetched(got, now)\n    with _lock:", "    at = now\n    with _lock:", "ответ из копии — с датой копии"),
    # Ревизия прав и кода 31.12.2026.
    ("if area in ESTAT_OK and isinstance(t, str):", "if area and isinstance(t, str):", "Евростат — только ЕС, ЕАСТ и кандидаты"),
    ('return (parts[3] != "estat" or parts[0] in ESTAT_OK) and all(', "return all(", "копия: Евростат — только разрешённые страны"),
    ("isinstance(m, str) and m.isascii() and m.isdigit()", "isinstance(m, str) and m.isdigit()", "копия: месяц — цифры ASCII"),
    ("                _st.job = job = None\n                _busy.clear()\n", "                _st.job = job = None\n",
     "поток не запустился — не залипаем"),
    ('    if pages not in (None, 1, "1"):', "    if False:", "вторая страница банка — в журнал"),
    ("return y * 12 + int(m.group(3)) * 3 - 1, \"Q\"", "return y * 12 + int(m.group(3)) * 3, \"Q\"", "квартал — последний месяц"),
    ('return f"{y}-Q{m // 3 + 1}" if freq == "Q"', 'return f"{y}-Q{m // 3}" if freq == "Q"', "квартал обратно"),
    ("m = PERIOD.fullmatch(period)", "m = PERIOD.match(period)", "период — целиком"),
    ("HISTORY_M = 120\n", "HISTORY_M = 15\n", "история — 10 лет"),
    ("    m = g.tm_year * 12 + g.tm_mon - 1 - back\n    return f\"{m // 12}{sep}", "    m = g.tm_year * 12 + g.tm_mon - 1\n    return f\"{m // 12}{sep}",
     "история — от сегодня назад"),
    ("if len(got) >= SOURCE_MIN:", "if got:", "мало рядов — не тот набор"),
    ("        if mono < due:\n            continue\n", "", "наборы — раз в SRC_TTL"),
    ("_st.src[name] = (mono + RETRY, old, at)", "_st.src[name] = (mono + RETRY, {}, at)",
     "молчит источник — прошлые ряды"),
    # Копия на диске.
    ("if all(_ok_series(k, v) for k, v in part.items()):", "if True:", "копия: каждый ряд проверен"),
    ("        and lo <= v <= hi for m, v in vals.items())", "        for m, v in vals.items())", "копия: числа"),
    ("parts[2] not in (\"M\", \"Q\")", "False", "копия: частота"),
    ("or parts[3] not in SRC_ORDER:", "or False:", "копия: источник"),
    ("_st.src[name] = (float(\"-inf\"), ser, at)", "_st.src[name] = (time.monotonic() + SRC_TTL, ser, at)", "копия: источник спросить сразу"),
    ("if name in _st.src or not isinstance(part, dict) or not part:", "if not isinstance(part, dict) or not part:",
     "свежее — не затирается копией"),
    # Сеть и кэш ответа.
    ("return u.scheme in SCHEMES and u.hostname in HOSTS", "return u.hostname in HOSTS", "сеть — только https"),
    ("u.hostname in HOSTS and not u.username", "not u.username", "сеть — только известные адреса"),
    ("while len(buf) <= limit:", "while len(buf) < limit:", "ответ больше limit — не ответ"),
    ("                if time.monotonic() > end:\n", "                if False:\n", "срок — на весь ответ"),
    ("build_opener(urllib.request.ProxyHandler({}), ", "build_opener(", "прокси из окружения не берётся"),
    ('        _log(f"{host}: {type(e).__name__}")\n', '        _log(f"{host}: {type(e).__name__}: {e}")\n', "в журнал — без текста ошибки"),
    ("if r is not None and r[\"countries\"]:", "if r is not None:", "пустая сборка — прошлый ответ"),
    # Ревизия 31.12.2026: перезапуск и ожидание первого ответа.
    ("        _from_copy()\n", "", "после перезапуска — сразу ответ из копии"),
    ('            _st.hit = (time.monotonic() - TTL, {"ok": True, "at": at, "countries": got})\n            _st.wake.set()\n',
     '            _st.hit = (time.monotonic() - TTL, {"ok": True, "at": at, "countries": got})\n', "ответ из копии будит ждущих"),
    ("        _st.job = None\n        _st.wake.set()\n", "        _st.job = None\n", "сборка кончилась — ждать нечего"),
    ("COLD_WAIT = 8.0\n", "COLD_WAIT = 50.0\n", "ждать меньше таймаута nginx"),
    ("        if not fresh and job is None and not _busy.is_set():", "        if not fresh:", "сборка — одним потоком"),
    ("fresh = hit is not None and time.monotonic() - hit[0] < TTL", "fresh = False", "свежий ответ — из кэша"),
]
# Правило владельца 29.12.2026: глобус бесплатный — ни сервер, ни экран не прячут его за Премиум.
FREE = [
    (f"{ROOT}/whale_api.py", '"liqs", "oihist", "digest",', '"liqs", "oihist", "macro", "digest",', "сервер: глобус не платный"),
    (f"{ROOT}/src/lib/upsell.ts", '"bsccopy", "calendar", "macro"] as const;', '"bsccopy", "calendar"] as const;',
     "экран: глобус открыт без Премиума"),
]


def run(path, cmd, muts):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    alive = []
    try:
        for a, b, name in muts:
            if src.count(a) != 1:
                sys.exit(f"мутация «{name}»: текст для замены найден {src.count(a)} раз — обновите список")
            with open(path, "w", encoding="utf-8") as f:
                f.write(src.replace(a, b))
            try:
                killed = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=180, check=False,
                                        env={**os.environ, "WT_MUTATION": "1"}).returncode != 0
            except subprocess.TimeoutExpired:
                killed = True
            tag = "убита   " if killed else ("экв.    " if name in EQUIV else "ВЫЖИЛА  ")
            print(tag + name, flush=True)
            if not killed and name not in EQUIV:
                alive.append(name)
    finally:
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
    return alive


a1 = run(f"{ROOT}/src/lib/macro.ts", ["node", "--test", "tests/macro.test.ts", "tests/macro.props.test.ts"], TS)
a2 = run(f"{ROOT}/wt_macro.py", [sys.executable, "-m", "unittest", "tests.test_macro_api", "tests.test_macro_security",
                                 "tests.test_macro_policy", "tests.test_macro_fuzz"], PY)
a3 = [n for path, x, y, name in FREE for n in run(path, [sys.executable, "-m", "unittest", "tests.test_macro_policy"], [(x, y, name)])]
alive = a1 + a2 + a3
total = len(TS) + len(PY) + len(FREE) - len(EQUIV)
print(f"ИТОГ: убито {total - len(alive)} из {total}; выжили: {alive}")
sys.exit(1 if alive else 0)
