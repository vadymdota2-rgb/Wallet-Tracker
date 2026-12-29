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
    ('pat >= at) return null;', 'pat > at) return null;', "предыдущий период — раньше последнего"),
    ("if (d !== -1 && d !== 0 && d !== 1) return null;", "", "тренд — из трёх"),
    ("Math.abs(v) <= VAL_MAX", "true", "число — в пределах"),
    ("if (!own(ISO2, code) ||", "if (", "страна — из списка"),
    ("!(COLORS as readonly string[]).includes(r[\"c\"])", "false", "цвет — из четырёх"),
    ("if (!key || !ind) return null;", "if (!key || !ind) continue;", "плохой показатель — без страны"),
    ("if (!Object.keys(i).length) return null;", "", "страна без показателей — нет"),
    ("raw[\"at\"] < T_MIN || raw[\"at\"] > T_MAX", "raw[\"at\"] < 0", "время ответа — правдоподобное"),
    ("out[c.c] += 1;", "out[c.c] = 1;", "легенда — счёт"),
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
    ("if 3 * score >= 4 * n:", "if 3 * score > 4 * n:", "ровно 2/3 — зелёный"),
    ("if 3 * score <= 2 * n:", "if 3 * score < 2 * n:", "ровно 1/3 — красный"),
    ("score = 2 * dirs.count(1) + dirs.count(0)", "score = 2 * dirs.count(1)", "без изменений — половина хорошего"),
    ("if n < MIN_IND:", "if n < 1:", "меньше трёх — серый"),
    ("if abs(delta) < EPS:", "if abs(delta) <= EPS:", "EPS — уже тренд"),
    ("delta = round(v - p, 6)", "delta = v - p", "разница — без двоичного хвоста"),
    ("return 1 if (delta > 0) == (IND[ind][0] > 0) else -1", "return 1 if delta > 0 else -1", "инфляция ниже — хорошо"),
    ('"cpi": (-1, -50.0, 1000.0)', '"cpi": (1, -50.0, 1000.0)', "направление инфляции"),
    ('"une": (-1, 0.0, 60.0)', '"une": (-1, -60.0, 60.0)', "безработица — не минус"),
    ("if now_month - last > (FRESH_Q if freq == \"Q\" else FRESH_M):", "if False:", "старый ряд — не считается"),
    ("(FRESH_Q if freq == \"Q\" else FRESH_M)", "FRESH_M", "квартальный — свежесть квартала"),
    ("prev = [m for m in series if last - LAG_MAX <= m <= last - LAG]", "prev = [m for m in series if m < last]",
     "тренд — за три месяца"),
    ("prev = [m for m in series if last - LAG_MAX <= m <= last - LAG]", "prev = [m for m in series if m <= last - LAG]",
     "тренд — не дальше LAG_MAX"),
    ("p = max(prev)", "p = min(prev)", "ближайшее раньше"),
    ('for freq in ("M", "Q"):', 'for freq in ("Q", "M"):', "месячная инфляция — раньше квартальной"),
    ("if area not in COUNTRIES or ind not in IND or when is None:", "if ind not in IND or when is None:", "только наши страны"),
    ("        if lo <= v <= hi:\n", "        if v == v:\n", "число — правдоподобное"),
    ("return y * 12 + int(m.group(3)) * 3 - 1, \"Q\"", "return y * 12 + int(m.group(3)) * 3, \"Q\"", "квартал — последний месяц"),
    ('return f"{y}-Q{m // 3 + 1}" if freq == "Q"', 'return f"{y}-Q{m // 3}" if freq == "Q"', "квартал обратно"),
    ("m = PERIOD.fullmatch(period)", "m = PERIOD.match(period)", "период — целиком"),
    ("if len(got) >= SOURCE_MIN[name]:", "if got:", "мало рядов — не тот набор"),
    ('SOURCE_MIN = {"stes": 20,', 'SOURCE_MIN = {"stes": 0,', "порог набора"),
    ("        if mono < due:\n            continue\n", "", "наборы — раз в SRC_TTL"),
    ("_st.src[name] = (mono + RETRY, _st.src.get(name, (0.0, {}))[1])", "_st.src[name] = (mono + RETRY, {})",
     "молчит ОЭСР — прошлые ряды"),
    ("m = g.tm_year * 12 + g.tm_mon - 1 - HISTORY_M", "m = g.tm_year * 12 + g.tm_mon - 1", "история — с запасом"),
    ("if all(_ok_series(k, v) for k, v in part.items()):", "if True:", "копия: каждый ряд проверен"),
    ("               and lo <= v <= hi for m, v in vals.items())", "               for m, v in vals.items())", "копия: числа"),
    ("parts[2] not in (\"M\", \"Q\")", "False", "копия: частота"),
    ("_st.src[name] = (float(\"-inf\"), ser)", "_st.src[name] = (time.monotonic() + SRC_TTL, ser)", "копия: ОЭСР спросить сразу"),
    ("if name in _st.src or not isinstance(part, dict) or not part:", "if not isinstance(part, dict) or not part:",
     "свежее — не затирается копией"),
    ("return u.scheme in SCHEMES and u.hostname in HOSTS", "return u.hostname in HOSTS", "сеть — только https"),
    ("u.hostname in HOSTS and not u.username", "not u.username", "сеть — только ОЭСР"),
    ("while len(buf) <= limit:", "while len(buf) < limit:", "ответ больше limit — не ответ"),
    ("                if time.monotonic() > end:\n", "                if False:\n", "срок — на весь ответ"),
    ("build_opener(urllib.request.ProxyHandler({}), ", "build_opener(", "прокси из окружения не берётся"),
    ('        _log(f"{host}: {type(e).__name__}")\n', '        _log(f"{host}: {type(e).__name__}: {e}")\n', "в журнал — без текста ошибки"),
    ("if r is not None and r[\"countries\"]:", "if r is not None:", "пустая сборка — прошлый ответ"),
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
                killed = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=180, check=False).returncode != 0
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
                                 "tests.test_macro_policy"], PY)
a3 = [n for path, x, y, name in FREE for n in run(path, [sys.executable, "-m", "unittest", "tests.test_macro_policy"], [(x, y, name)])]
alive = a1 + a2 + a3
total = len(TS) + len(PY) + len(FREE) - len(EQUIV)
print(f"ИТОГ: убито {total - len(alive)} из {total}; выжили: {alive}")
sys.exit(1 if alive else 0)
