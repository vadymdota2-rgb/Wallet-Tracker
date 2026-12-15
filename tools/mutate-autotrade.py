"""Мутационная проверка автоторговли (сторона приложения): python3 tools/mutate-autotrade.py

Портим по одному месту проверку ответа во вкладке (src/lib/autotrade.ts) и
сборку ответа на сервере (wt_autotrade.py) и гоняем их тесты. Убитая
мутация — тесты заметили порчу; выжившая — дыра в тестах. Файл после
каждой мутации возвращается как был. Торговлю (службу на сервере) проверяет
WhaleScanner/tools/mutate-autotrade.py.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EQUIV: set[str] = set()

TS = [
    ('    && opt(v["bitget"], venue)', '    ', 'договор: Bitget — по договору'),
    ('    && opt(v["bitget_elite"], venue);', '    ;', 'договор: портфель элитного трейдера — по договору'),
    ('const venue = (b: unknown) => isObj(b) && bool(b["on"]) && (b["live"] === null || live(b["live"]));',
     'const venue = (b: unknown) => isObj(b) && (b["live"] === null || live(b["live"]));', 'договор: Bitget — «Старт» флагом'),
    ('const venue = (b: unknown) => isObj(b) && bool(b["on"]) && (b["live"] === null || live(b["live"]));',
     'const venue = (b: unknown) => isObj(b) && bool(b["on"]);', 'договор: Bitget — его состояние по договору'),
    (' && opt(v["last"], num)\n', '\n', "сохранённые: последняя сделка — число"),
    ('  && opt(v["first"], num)\n', '\n', "сохранённые: первая фьючерсная сделка — число"),
    ('  && opt(v["perp"], (p) => isObj(p) && nums(p, ["closes", "wr", "from", "place"])', '  && opt(v["perp"], (p) => isObj(p) && nums(p, ["closes", "from", "place"])', "рейтинг: винрейт — число"),
    ('  && opt(v["perp"], (p) => isObj(p) && nums(p, ["closes", "wr", "from", "place"])', '  && opt(v["perp"], (p) => isObj(p) && nums(p, ["closes", "wr", "place"])', "рейтинг: с какой сделки история — число"),
    ('    && (p["pf"] === null || num(p["pf"])) && opt(p["loss"], bool))', '    && opt(p["loss"], bool))', "рейтинг: профит-фактор — число или ∞"),
    ('    && (p["pf"] === null || num(p["pf"])) && opt(p["loss"], bool))', '    && (p["pf"] === null || num(p["pf"])))', "рейтинг: «в убытке» — да/нет"),
    ('isObj(v) && num(v["at"]) && opt(v["first"], num) && isObj(v["perp"])', 'isObj(v) && num(v["at"]) && isObj(v["perp"])', "профиль: первая фьючерсная сделка — число"),
    ('  if (min < 1) return "только что";', '  if (min < 0) return "только что";', 'последняя сделка: меньше минуты — «только что»'),
    ('  return d < 1 ? "счёту меньше дня"', '  return d < 0 ? "счёту меньше дня"', 'сколько дней счёту: меньше дня — так и пишем'),
    ('  const d = Math.floor((now - first) / 86_400_000);', '  const d = Math.round((now - first) / 86_400_000);', 'сколько дней счёту: полные сутки'),
    ('  return h ? `${d} д ${h} ч назад` : `${days(d)} назад`;', '  return `${d} д ${h} ч назад`;', 'последняя сделка: ровно сутки — «N дней назад»'),
    ('  return `${n} ${d === 1 && h !== 11 ? "день" : d >= 2 && d <= 4 && (h < 12 || h > 14) ? "дня" : "дней"}`;', '  return `${n} ${d === 1 ? "день" : d >= 2 && d <= 4 ? "дня" : "дней"}`;', 'последняя сделка: 11–14 дней — «дней»'),
    ('  if (hours < 24) return `${hours} ч назад`;', '  if (hours < 48) return `${hours} ч назад`;', 'последняя сделка: от суток — дни'),
    ('    && opt(v["accounts"], (a) => arr(a, account)) && opt(v["kept"], (a) => arr(a, kept))', '    && opt(v["kept"], (a) => arr(a, kept))', 'счета друзей — по договору'),
    ('    && opt(v["accounts"], (a) => arr(a, account)) && opt(v["kept"], (a) => arr(a, kept))', '    && opt(v["accounts"], (a) => arr(a, account))', 'сохранённые трейдеры — по договору'),
    ('  return validAutotrade(r) ? r : null;', '  return r;', 'ответ без проверки не проходит'),
    ('    && bool(v["on"])\n', '', 'модуль включён — да/нет'),
    ('  && v.every((x, i) => (kinds[i] === "s" ? str(x) : kinds[i] === "b" ? bool(x) : num(x)));', '  ;', "трейдер: строки таблиц — по образцу"),
    ('    && (r["profile"] === null || profile(r["profile"])) && (r["kept"] === null || kept(r["kept"]))', '    && (r["kept"] === null || kept(r["kept"]))', "трейдер: профиль — проверен"),
    ('  return (r["card"] === null || card(r["card"]))', '  return true', "трейдер: из отбора — только числа"),
    ('nums(k, ["at", "wallets", "hot"])', 'nums(k, ["at", "wallets"])', "опрос: число трейдеров с копиями — число"),
    ("const SCAN_SEC = 12;", "const SCAN_SEC = 30;", "круг опроса: пять трейдеров в минуту"),
    ("  return sec < 60 ? `${sec} с круг` : `${Math.ceil(sec / 60)} мин круг`;", "  return `${Math.ceil(sec / 60)} мин круг`;", "круг опроса: меньше минуты — в секундах"),
    ("  const ref = op.mark !== undefined && op.mark > 0 ? op.mark : op.px;", "  const ref = op.px;", "ликвидация: запас — от нынешней цены"),
    ("(op.side > 0 ? ref - op.liq : op.liq - ref)", "(ref - op.liq)", "ликвидация: запас шорта — вверх"),
    ("  return Math.max(0, ((op.side", "  return (((op.side", "ликвидация: за ценой — 0, не минус"),
    ("  if (op.liq === undefined || !(op.liq > 0) || !(ref > 0)) return null;", "  if (op.liq === undefined) return null;", "ликвидация: нет оценки — null"),
    ('"upl", "liq", "margin_pct"', '"upl", "margin_pct"', "ликвидация: цена — число"),
    ("    && arr(r[\"trades\"], liveTrade) && arr(r[\"opens\"], liveOpen) && arr(r[\"events\"], str)", "    && arr(r[\"opens\"], liveOpen) && arr(r[\"events\"], str)", "разворот друга — сделки по договору"),
    ("&& str(v[\"why\"]) && opt(v[\"wallet\"], str);", "&& str(v[\"why\"]);", "сделка — трейдер по договору"),
    ("/^[0-9a-f]{8}$/.test(v[\"id\"] as string)", "true", "счёт друга: id — 8 hex-знаков"),
    ("bool(v[\"simulated\"]) && (v[\"equity\"] === null || num(v[\"equity\"]))", "bool(v[\"simulated\"]) && true", "счёт друга: капитал — число или нет"),
    ("typeof v === \"number\" && Number.isFinite(v)", "typeof v === \"number\"", "число — конечное"),
    ("const side = (v: unknown): boolean => v === 1 || v === -1;", "const side = (v: unknown): boolean => typeof v === \"number\";",
     "сторона — 1 или −1"),
    ("  return isObj(v) && v[\"ok\"] === true\n", "  return isObj(v)\n", "ok: true"),
    ("    && arr(v[\"opens\"], liveOpen)\n", "    && Array.isArray(v[\"opens\"])\n", "позиции бота — по договору"),
    ("&& arr(v[\"events\"], str)", "", "журнал — строки"),
    ("-USDT-SWAP$|", "", "короткое имя — USDT-SWAP"),
    ("|-USD[CT]?_UM_XPERP-\\d+$", "", "короткое имя — европейский бессрочный"),
    ("    && opt(v[\"key_problem\"], str) && opt(v[\"skips_24h\"], (k) => isObj(k) && Object.values(k).every(num))", "",
     "запрет ключу и пропуски — по договору"),
    ("Object.entries(k).sort((a, b) => b[1] - a[1])", "Object.entries(k)", "пропуски — по убыванию"),
    ("nums(x, [\"day\", \"count\", \"wallets\"]) && arr(x[\"top\"], leader)", "true", "трейдеры на сутки — по договору"),
    ("\n    && opt(v[\"pending\"], (k) => isObj(k) && str(k[\"inst\"]) && side(k[\"side\"]) && nums(k, [\"px\", \"at\"]))", "",
     "ордер входа — по договору"),
    ("[\"mark\", \"upl\", \"liq\", \"margin_pct\", \"lev\", \"slot\", \"slot_cap\"].every((k) => opt(v[k], num))", "true", "позиция: цена, доход, маржа, плечо — числа"),
    (" && opt(v[\"wallet\"], str) && opt(v[\"exit_why\"], str) && opt(v[\"exit_maker\"], bool);", ";", "позиция: трейдер и причина выхода — строки"),
    (" && opt(v[\"exit_maker\"], bool);", ";", "позиция: выход лимитом — только да/нет"),
    (" && opt(x[\"funnel\"], funnel)\n", "\n", "отбор по шагам — по договору"),
    ("\n      && opt(x[\"kept\"], num) && opt(x[\"banned\"], num) && opt(x[\"hl_ok\"]", "\n      && opt(x[\"banned\"], num) && opt(x[\"hl_ok\"]", "сохранённых вне отбора — число по договору"),
    ("\n      && opt(x[\"kept\"], num) && opt(x[\"banned\"], num) && opt(x[\"hl_ok\"]", "\n      && opt(x[\"kept\"], num) && opt(x[\"hl_ok\"]", "бан: сколько забанено — число по договору"),
    ('\n    && opt(v["banned"], (a) => arr(a, (b) => isObj(b) && str(b["wallet"]) && num(b["at"])))', '', "бан: список забаненных — по договору"),
    ("Array.isArray(v) && v.length === 2 && str(v[0]) && num(v[1]);", "Array.isArray(v);", "шаг отбора — [название, число]"),
    ("  && opt(v[\"td\"], str)", "", "позиция бота: режим маржи — строка"),
    (", \"slot\", \"slot_cap\"].every((k) => opt(v[k], num))", "].every((k) => opt(v[k], num))", "позиция: стойло — число"),
    ("\n    && opt(v[\"scan\"], (k) => isObj(k) && typeof k[\"wallet\"] === \"string\" && nums(k, [\"at\", \"wallets\", \"hot\"]) && bool(k[\"ok\"]))", "",
     "опрос по кругу — по договору"),
    ('&& opt(v["near"], str);', ';', 'вкладка: пограничный — правило строкой'),
    ('      && opt(x["hl_near"], num) && opt(x["near_total"], num) && opt(x["near_wait"], num)', '', 'пограничные: счётчики — числа'),
    ('  && opt(v["hl"], (h) => h === "ok" || h === "wait") && opt', '  && opt', 'кандидат: перепроверка — ok/wait'),
    ('&& opt(x["hl_ok"], num) && opt(x["hl_wait"], num)', '&& opt(x["hl_ok"], num)', 'перепроверка: проверяются — число'),
    ('&& opt(x["hl_ok"], num) && opt(x["hl_wait"], num)', '&& opt(x["hl_wait"], num)', 'перепроверка: подтверждены — число'),
    ('      && opt(x["hl_out"], (o) => arr(o, (r) => isObj(r) && str(r["wallet"]) && arr(r["fails"], str)))\n', '\n', 'перепроверка: отсеянные — по договору'),
    ('      && opt(x["near_out"], (o) => arr(o, (r) => isObj(r) && str(r["wallet"]) && str(r["rule"]) && arr(r["fails"], str))))', '      )', 'перепроверка: пограничные отсеянные — по договору'),
    ('&& str(r["wallet"]) && str(r["rule"]) && arr(r["fails"], str))))', '&& str(r["wallet"]) && arr(r["fails"], str))))', 'договор: пограничные отсеянные — правило строкой'),
    ('isObj(v) && numObj({ ...v, fails: 0, unsure: 0, capped: 0 }) && opt', 'isObj(v) && opt', 'карточка отбора: числа — числа'),
    ('  && opt(v["unsure"], (a) => arr(a, str)) && opt', '  && opt', 'вкладка: «не проверить» — строки'),
    ('opt(v["fails"], (a) => arr(a, str))', 'true', 'вкладка: правила сохранённого — строки'),
    ('opt(v["capped"], bool);', 'true;', 'карточка сохранённого: «не всё окно» — да/нет'),
    ('  && opt(v["card"], card);', ';', 'сохранённый: карточка отбора — по договору'),
]
PY = [
    ('    if not os.path.isdir(home):\n        return None\n    return {"on": is_on(home), "live": live(home, now)}', '    return {"on": is_on(home), "live": live(home, now)}', 'Bitget: не подключали — нет'),
    ('    return {"on": is_on(home), "live": live(home, now)}', '    return {"on": is_on(data_dir), "live": live(home, now)}', 'Bitget: свой «Старт» — отдельно от OKX'),
    ('    if bitget(data_dir, elite=elite) is None:\n        return {"ok": False, "error": "no_bitget"}', '    if False:\n        return {"ok": False, "error": "no_bitget"}', 'Bitget: кнопка без Bitget — no_bitget'),
    ('    if bitget(data_dir, elite=elite) is None:', '    if bitget(data_dir) is None:', 'Bitget: кнопка портфеля — только если его подключали'),
    ('    why = _try_set(on, os.path.join(data_dir, BITGET_ELITE_DIR if elite else BITGET_DIR))', '    why = _try_set(on, data_dir)', 'Bitget: кнопка — в его каталог'),
    ('    why = _try_set(on, os.path.join(data_dir, BITGET_ELITE_DIR if elite else BITGET_DIR))', '    why = _try_set(on, os.path.join(data_dir, BITGET_DIR))',
     'Bitget: кнопка портфеля — в его каталог'),
    ('    why = _try_set(on, os.path.join(data_dir, BITGET_ELITE_DIR if elite else BITGET_DIR))\n    if why:\n        return why',
     '    why = _try_set(on, os.path.join(data_dir, BITGET_ELITE_DIR if elite else BITGET_DIR))\n    if False:\n        return why', 'Bitget: не записать — no_write'),
    ('"banned": ban, **({"bitget": bg} if bg is not None else {}),', '"banned": ban,', 'Bitget: во вкладку'),
    ('**({"bitget": bg} if bg is not None else {}),', '"bitget": bg,', 'Bitget: не подключали — в ответе нет'),
    ('            **({"bitget_elite": el} if el is not None else {})}', '            }', 'Bitget: портфель элитного трейдера — во вкладку'),
    ('            **({"bitget_elite": el} if el is not None else {})}', '            "bitget_elite": el}', 'Bitget: портфель не подключали — в ответе нет'),
    ('    home = os.path.join(data_dir, BITGET_ELITE_DIR if elite else BITGET_DIR)', '    home = os.path.join(data_dir, BITGET_DIR)', 'Bitget: портфель — свой каталог'),
    ('    bg, el = bitget(data_dir), bitget(data_dir, elite=True)', '    bg, el = bitget(data_dir), bitget(data_dir)', 'Bitget: во вкладку — состояние портфеля'),
    ('**({"near": near[:120]} if isinstance(near, str) and near else {})})', '**({"near": near} if isinstance(near, str) and near else {})})', 'пограничный: правило — не длиннее 120'),
    ('**({"near": near[:120]} if isinstance(near, str) and near else {})})', '**({"near": near[:120]} if near else {})})', 'пограничный: правило — строка'),
    ('**({"near": near[:120]} if isinstance(near, str) and near else {})})', '})', 'пограничный: пометка — во вкладку'),
    ('("hl_ok", "hl_wait", "hl_near", "near_total", "near_wait")', '("hl_ok", "hl_wait", "near_total", "near_wait")', 'пограничные: найдено — во вкладку'),
    ('("hl_ok", "hl_wait", "hl_near", "near_total", "near_wait")', '("hl_ok", "hl_wait", "hl_near", "near_wait")', 'пограничные: всего — во вкладку'),
    ('("hl_ok", "hl_wait", "hl_near", "near_total", "near_wait")', '("hl_ok", "hl_wait", "hl_near", "near_total")', 'пограничные: ещё проверяем — во вкладку'),
    ('    if hl is not None:\n        card = hl', '    if False:\n        card = hl', 'разворот: карточка Hyperliquid — первой (и прошлых суток)'),
    ('**({"hl": hl} if hl in ("ok", "wait") else {}),', '**({"hl": hl} if hl else {}),', 'кандидат: перепроверка — только ok/wait'),
    ('**({"hl": hl} if hl in ("ok", "wait") else {}),', '', 'кандидат: перепроверка — во вкладку'),
    ('    out = [{"wallet": o["wallet"][:66], "fails": [x[:120] for x in o["fails"][:16] if isinstance(x, str)]}', '    out = [{"wallet": o["wallet"][:66], "fails": [x[:120] for x in o["fails"][:16]]}', 'отсеянные: правила — строки'),
    ('    out = [{"wallet": o["wallet"][:66], "fails": [x[:120] for x in o["fails"][:16] if isinstance(x, str)]}', '    out = [{"wallet": o["wallet"][:66], "fails": [x for x in o["fails"][:16] if isinstance(x, str)]}', 'отсеянные: правило — не длиннее 120'),
    ('"rule": o["rule"][:120], "fails": [x[:120] for x in o["fails"][:16] if isinstance(x, str)]}', '"rule": o["rule"][:120], "fails": [x[:120] for x in o["fails"][:16]]}', 'пограничные отсеянные: причины — строки'),
    ('"rule": o["rule"][:120], "fails"', '"rule": o["rule"], "fails"', 'пограничные отсеянные: правило — не длиннее 120'),
    ('                and isinstance(o.get("rule"), str) and isinstance(o.get("fails"), list)]', '                and isinstance(o.get("fails"), list)]', 'пограничные отсеянные: правило — строка'),
    ('for o in _list(v.get("near_out"))[:TOP_MAX] if isinstance(o, dict) and isinstance(o.get("wallet"), str)', 'for o in _list(v.get("near_out"))[:TOP_MAX] if isinstance(o, dict)', 'пограничные отсеянные: кошелёк — строка'),
    ('           and isinstance(o.get("fails"), list)]', '           ]', 'отсеянные: правила — список'),
    ('for o in _list(v.get("hl_out"))[:TOP_MAX] if isinstance(o, dict) and isinstance(o.get("wallet"), str)', 'for o in _list(v.get("hl_out"))[:TOP_MAX] if isinstance(o, dict)', 'отсеянные: кошелёк — строка'),
    ('("hl_ok", "hl_wait", "hl_near", "near_total", "near_wait")', '("hl_ok", "hl_near", "near_total", "near_wait")', 'перепроверка: проверяются — во вкладку'),
    ('            **hl, **({"hl_out": out} if isinstance(v.get("hl_out"), list) else {}),', '            **hl, "hl_out": out,', 'перепроверка: нет её — без отсеянных'),
    ('            **({"near_out": near_out} if isinstance(v.get("near_out"), list) else {})}', '            "near_out": near_out}', 'перепроверка: нет её — без пограничных отсеянных'),
    ('                    lead[k] = max(0, lead[k] - sum(1 for t in cut if t.get("hl") == mark))', '                    pass', 'бан: и в счётчиках перепроверки'),
    ('    if not isinstance(c, dict) or _i(c.get("day")) <= 0:', '    if not isinstance(c, dict):', 'карточка сохранённого: без суток — нет'),
    ('[x[:120] for x in v[:16] if isinstance(x, str)] if isinstance(v, list) else []', '[x[:120] for x in v[:16]] if isinstance(v, list) else []', 'карточка сохранённого: правила — строки'),
    ('[x[:120] for x in v[:16] if isinstance(x, str)] if isinstance(v, list) else []', '[x for x in v[:16] if isinstance(x, str)] if isinstance(v, list) else []', 'карточка сохранённого: правило — не длиннее 120'),
    ('[x[:120] for x in v[:16] if isinstance(x, str)] if isinstance(v, list) else []', '[x[:120] for x in v[:16] if isinstance(x, str)]', 'карточка сохранённого: правила — список'),
    ('"unsure": _names(c.get("unsure")),', '"unsure": [],', 'карточка сохранённого: чего не проверить — во вкладку'),
    ('**({"from": first} if first > 0 else {}),', '**({"from": first}),', 'карточка сохранённого: «с какой даты» — только время'),
    ('**({"capped": True} if c.get("capped") is True else {})}', '**({"capped": True} if c.get("capped") else {})}', 'карточка сохранённого: «не всё окно» — только да'),
    ('        card = _kept_card(cards.get(r["wallet"]))', '        card = _kept_card(None)', 'сохранённые: карточка отбора — во вкладку'),
    ('            r["last"] = last[r["wallet"]]', '            pass', 'сохранённые: последняя сделка — во вкладку'),
    ('        if first > 0:   # первая фьючерсная', '        if True:   # первая фьючерсная', 'сохранённые: нет первой фьючерсной сделки — без поля'),
    ('            r["first"] = first', '            pass', 'сохранённые: сколько дней счёту — во вкладку'),
    ('    return {"at": _i(v.get("at")), **({"first": first} if first > 0 else {}),', '    return {"at": _i(v.get("at")),', 'профиль: первая фьючерсная сделка — во вкладку'),
    ('    os.fchmod(fd, 0o600)   # создан прежней версией с другими правами — только владельцу', '    pass', "замок списка друзей — только владельцу"),
    ('        s["loss"] = (s["roi"] is not None and s["roi"] < 0) or (s["pf"] is not None and s["pf"] < 1)',
     '        s["loss"] = s["pf"] is not None and s["pf"] < 1', "рейтинг: ROI за всё время ниже 0 — в чистом убытке"),
    ('        s["loss"] = (s["roi"] is not None and s["roi"] < 0) or (s["pf"] is not None and s["pf"] < 1)',
     '        s["loss"] = s["roi"] is not None and s["roi"] < 0', "рейтинг: профит-фактор ниже 1 — в чистом убытке"),
    ('    ranked = [*_rank([r for r in rated if not r["perp"]["loss"]]), *_rank([r for r in rated if r["perp"]["loss"]])]',
     '    ranked = _rank(rated)', "рейтинг: в чистом убытке — после прибыльных"),
    ('    ranked = [*_rank([r for r in rated if not r["perp"]["loss"]]), *_rank([r for r in rated if r["perp"]["loss"]])]',
     '    ranked = [*[r for r in rated if not r["perp"]["loss"]], *_rank([r for r in rated if r["perp"]["loss"]])]', "рейтинг: прибыльные — по трём местам"),
    ('    ranked = [*_rank([r for r in rated if not r["perp"]["loss"]]), *_rank([r for r in rated if r["perp"]["loss"]])]',
     '    ranked = [*_rank([r for r in rated if not r["perp"]["loss"]]), *[r for r in rated if r["perp"]["loss"]]]', "рейтинг: убыточные между собой — по трём местам"),
    ('    return w.lower() if isinstance(w, str) and _WALLET.fullmatch(w) else None', '    return w if isinstance(w, str) and _WALLET.fullmatch(w) else None', "кошелёк владельца — в нижнем регистре"),
    ('        if isinstance(w, str) and _WALLET.fullmatch(w) and t > last.get(w, 0):', '        if isinstance(w, str) and _WALLET.fullmatch(w):', 'последняя сделка: позднее из опроса и профиля'),
    ('        if w not in have and t > at and t > removed.get(w, -1):', '        if w not in have:', "сохранённые: добавленный — виден сразу, удалённый позже — нет"),
    ('        return {"ok": False, "error": "bad_wallet"}\n    err = _stamp(data_dir, w, ("kept_added.json",), ("kept_banned.json",))', '        pass\n    err = _stamp(data_dir, w, ("kept_added.json",), ("kept_banned.json",))', "сохранить: только годный кошелёк"),
    ('    err = _stamp(data_dir, w, ("kept_added.json",), ("kept_banned.json",))', '    err = _stamp(data_dir, w, ("kept_added.json",), ())', "сохранить: бан снят"),
    ('        return {"ok": False, "error": "bad_wallet"}\n    err = _stamp(data_dir, w, ("kept_banned.json", "kept_removed.json"))', '        pass\n    err = _stamp(data_dir, w, ("kept_banned.json", "kept_removed.json"))', "бан: только годный кошелёк"),
    ('    err = _stamp(data_dir, w, ("kept_banned.json", "kept_removed.json"))', '    err = _stamp(data_dir, w, ("kept_banned.json",))', "бан: сохранённый — удалён"),
    ('        return {"ok": False, "error": "bad_wallet"}\n    err = _stamp(data_dir, w, (), ("kept_banned.json",))', '        pass\n    err = _stamp(data_dir, w, (), ("kept_banned.json",))', "снять бан: только годный кошелёк"),
    ('                    del got[w]', '                    pass', "снять бан: убрать из файла"),
    ('            return str(e.strerror or e)', '            return ""', "списки владельца: не записалось — no_write"),
    ('        top = [t for t in lead["top"] if t["wallet"] not in gone]', '        top = lead["top"]', "бан: из отобранных во вкладке — сразу"),
    ('    for w in _list(v.get("top"))[:TOP_MAX + KEPT_MAX]:', '    for w in _list(v.get("top"))[:TOP_MAX]:', "отобранные: кандидаты и сверх них сохранённые"),
    ('                                                     key=lambda kv: -kv[1])][:KEPT_MAX]', '                                                     key=lambda kv: kv[1])][:KEPT_MAX]', "бан: новые — первыми"),
    ('    for r in _list(got.get("kept"))[:KEPT_MAX]:', '    for r in _list(got.get("kept"))[:200]:', "сохранённые: служба их не ограничивает — во вкладке все (до KEPT_MAX)"),
    ('        if cut:   # и в счётчиках', '        if not cut:   # и в счётчиках', "свежий бан: счётчики отобранных и забаненных — сразу"),
    ('            **({"kept": int(kept)} if kept is not None else {}), **({"banned": int(ban)} if ban is not None else {}),', '            **({"kept": int(kept)} if kept is not None else {}),', "бан: сколько забанено — во вкладку"),
    ('    return [x for x in (_row(r, kinds) for r in _list(v)[:limit]) if x is not None]', '    return [_row(r, kinds) for r in _list(v)[:limit]]', "трейдер: мусорные строки — без них"),
    ('"orders": [r for r in _rows(v.get("orders"), "ssnnnsb") if r[1] in ("buy", "sell")]', '"orders": _rows(v.get("orders"), "ssnnnsb")', "трейдер: сторона ордера — buy/sell"),
    ('        if dex in ("main", "xyz") and isinstance(st, dict):', '        if isinstance(st, dict):', "трейдер: площадки — только main и xyz"),
    ('    if not (isinstance(wallet, str) and _WALLET.fullmatch(wallet)):\n        return {"ok": False, "error": "not_found"}\n    d = os.path.join(data_dir, "live")', '    d = os.path.join(data_dir, "live")', "трейдер: кошелёк — только адрес"),
    ("    os.fchmod(fd, 0o600)   # временный", "    pass   # временный", "файлы модуля: временный от прежней записи — тоже 600"),
    ('"hot": max(0, _i(sc.get("hot")))', '"hot": _i(sc.get("hot"))', "опрос: трейдеров с копиями — не меньше 0"),
    ("    if liq is not None and liq > 0:", "    if liq is not None:", "ликвидация: ноль и минус — нет"),
    ('or not any(r["id"] == acc for r in _registry(data_dir)):\n        return {"ok": False, "error": "not_found"}\n    d = ', ':\n        return {"ok": False, "error": "not_found"}\n    d = ', "разворот друга — только из списка"),
    ('for t in trades[-ACCOUNT_TRADES:]]', 'for t in trades]', "разворот друга — последние 200 сделок"),
    ('        out["wallet"] = v["wallet"][:66]   # трейдер, за которым была сделка', '        pass', "сделка — с трейдером"),
    ("    why = _service(data_dir)\n    if why:\n        return {\"ok\": False, \"error\": why}\n    with _reg_lock(data_dir):", "    with _reg_lock(data_dir):", "друг: ключ — только при живой службе"),
    ("    return \"\" if got.get(\"vault\") is True else \"no_vault\"", "    return \"\"", "друг: нет ключа хранилища — ключ не берём"),
    ("int(time.time() * 1000) - _i(got.get(\"at\")) > SERVICE_BEAT_MS:", "False:", "друг: служба молчит 2 минуты — не работает"),
    ("            + (1 if isinstance(st.get(\"entering\"), dict) else 0),   # вход идёт — уже позиция", "            + 0,", "друг: вход идёт — не удалить"),
    ("    if is_on(home) or _brief(home, 0)[\"opens\"]:", "    if is_on(home):", "друг: с позициями бота — не удалить (кратко)"),
    ("if (w := _try_set(on, _home(data_dir, r[\"id\"])))), None)", "if (w := None)), None)", "друзья: «Старт всем»/«Стоп всем»"),
    ("    if why:\n        return why\n    print(f\"[AUTO] все счета друзей:", "    print(f\"[AUTO] все счета друзей:", "друзья: «Старт всем» — отказ записи с причиной"),
    ("                if pnl is not None:\n                    n, net = n + 1, net + pnl", "                if pnl is not None:\n                    n, net = n + 1, net", "друг: итог — сумма сделок"),
    ("0 < len(v) <= 128 and v.isascii()", "0 < len(v) and v.isascii()", "друг: ключ — до 128 знаков"),
    ("    if len(rows) >= ACCOUNTS_MAX:", "    if len(rows) > ACCOUNTS_MAX:", "друг: не больше 10 счетов"),
    ("if isinstance(r, dict) and isinstance(r.get(\"id\"), str) and _ACC_ID.fullmatch(r[\"id\"])][:ACCOUNTS_MAX]", "if isinstance(r, dict) and isinstance(r.get(\"id\"), str)][:ACCOUNTS_MAX]", "друг: id — 8 hex-знаков (не путь)"),
    ("    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)", "    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644)", "друг: входящий ключ — только владельцу (600)"),
    ("        shutil.rmtree(home, ignore_errors=True)", "        pass", "друг: удалён — ключ стёрт"),
    ("            _archive_trades(data_dir, home, str(acc))\n", "", "друг: удалён — его сделки в историю (сохранённые трейдеры)"),
    ("        if removed.get(r[\"wallet\"], -1) >= at:\n            continue", "        if False:\n            continue", "сохранённый: удалённый владельцем — сразу без него"),
    ('        return {"ok": False, "error": "bad_wallet"}\n    err = _stamp(data_dir, w, ("kept_removed.json",))', '        pass\n    err = _stamp(data_dir, w, ("kept_removed.json",))', "сохранённый: удалить — только годный кошелёк"),
    ("    with _reg_lock(data_dir):\n        if not any(r[\"id\"] == acc for r in _registry(data_dir)):\n            return {\"ok\": False, \"error\": \"not_found\"}\n        why = _service(data_dir)",
     "    with contextlib.nullcontext():\n        if not any(r[\"id\"] == acc for r in _registry(data_dir)):\n            return {\"ok\": False, \"error\": \"not_found\"}\n        why = _service(data_dir)",
     "друг: новый ключ — под замком списка (не в удалённый счёт)"),
    ("    os.makedirs(data_dir, mode=0o700, exist_ok=True)   # каталог модуля — только владельцу, как везде",
     "    os.makedirs(data_dir, exist_ok=True)", "замок списка друзей: каталог — 700"),
    ("    with _reg_lock(data_dir):   # не воскрешать каталог удалённого счёта", "    with contextlib.nullcontext():",
     "друг: «Старт»/«Стоп» — под замком списка"),
    ("    if hit is not None and hit[:2] == (st.st_mtime_ns, st.st_size):", "    if False:", "друг: итог сделок — из памяти"),
    ("    if hit is not None and hit[:2] == (st.st_mtime_ns, st.st_size):", "    if hit is not None:", "друг: итог сделок — заново, когда файл изменился"),
    ("    if isinstance(sl, int) and not isinstance(sl, bool) and 0 <= sl < 100:", "    if sl is not None:", "сервер: стойло — целое"),
    ("\"ok\": sc.get(\"ok\") is True}", "\"ok\": bool(sc.get(\"ok\"))}", "сервер: опрос — удачно только да"),
    ("    if px is None or px <= 0 or at is None:", "    if px is None or at is None:", "сервер: цена входа — положительная"),
    ("    if not isinstance(e, dict) or not isinstance(e.get(\"inst\"), str) or _side(e.get(\"side\")) is None:",
     "    if not isinstance(e, dict):", "сервер: ордер входа — с бумагой и стороной"),
    ("if x is not None][:12]\n", "if x is not None]\n", "сервер: записей позиций бота — не больше 12"),
    ("_list(st.get(\"opens\"))) if x is not None][:12]", "_list(st.get(\"opens\")))][:12]", "сервер: испорченная позиция — не в ответ"),
    ("_list(state.get(\"opens\"))) if x is not None][:12]", "_list(state.get(\"opens\")))][:12]", "разворот друга: испорченная позиция — не в ответ"),
    ("for k in (\"mark\", \"upl\", \"margin_pct\", \"lev\", \"slot_cap\"):", "for k in (\"mark\", \"upl\"):", "сервер: маржа и плечо позиции — во вкладку"),
    ("    if isinstance(v.get(\"wallet\"), str) and v[\"wallet\"]:\n        out[\"wallet\"] = v[\"wallet\"][:66]      #", "    if False:\n        out[\"wallet\"] = v[\"wallet\"][:66]      #", "сервер: трейдер позиции — во вкладку"),
    ("    return x if math.isfinite(x) else None\n", "    return x\n", "сервер: NaN и бесконечность — не числа"),
    ("    return v if v in (1, -1) and not isinstance(v, bool) else None\n", "    return v if isinstance(v, int) else None\n",
     "сервер: сторона — 1 или −1"),
    ("        \"alive\": bool(beat) and now_ms - beat < 120_000,", "        \"alive\": bool(beat),", "сервер: служба молчит 2 минуты — не жива"),
    ("\"error\": str(st.get(\"error\") or \"\"), \"equity\": _f(st.get(\"equity\")),", "\"error\": str(st.get(\"error\") or \"\"), \"equity\": st.get(\"equity\"),", "сервер: капитал — число или null"),
    ("if isinstance(e, str)][-20:],", "if isinstance(e, str)],", "сервер: журнал — 20 строк"),
    ("for t in trades[-50:]],", "for t in trades],", "сервер: сделки — 50 последних"),
    ("if k not in (\"fee\", \"funding\")} for t in trades[-50:]]", "} for t in trades[-50:]]", "сервер: в сделках — только то, что рисует вкладка"),
    ("if k not in (\"fee\", \"funding\")} for t in trades[-ACCOUNT_TRADES:]]", "} for t in trades[-ACCOUNT_TRADES:]]", "разворот друга: в сделках — только то, что рисует вкладка"),
    ("not now_ms - 24 * 3_600_000 < hour + 3_600_000", "False", "сервер: пропуски — только за сутки"),
    ("            if isinstance(code, str) and x is not None and x > 0:", "            if isinstance(code, str):",
     "сервер: пропуски — только числа"),
    ("key_problem = kp[\"why\"] if isinstance(kp, dict) and isinstance(kp.get(\"why\"), str) else \"\"",
     "key_problem = \"\"", "сервер: запрет ключу — во вкладку"),
    ("    if isinstance(ex, dict) and isinstance(ex.get(\"why\"), str):", "    if isinstance(ex, dict):", "сервер: причина выхода — только строка"),
    ("        if isinstance(mk, dict) and mk.get(\"done\") is not True:", "        if isinstance(mk, dict):", "сервер: лимит выхода снят — уже «по рынку»"),
    ("and v.get(\"permanent\") is True", "", "сервер: исключённые — только на неделю (не 15-минутные паузы)"),
    (" and now_ms - (_f(v.get(\"at\")) or 0) < BLOCK_MS)", ")", "сервер: неделя прошла — бумага не исключена"),
    ("    return int(x) if x is not None and abs(x) < 1e15 else 0\n", "    return int(x) if x is not None else 0\n", "сервер: время — разумное число"),
    ("if isinstance(p, dict) and isinstance(p.get(\"instId\"), str)]", "if isinstance(p, dict)]", "сервер: позиция — с именем бумаги"),
    ("            if n is not None:\n                rows.append", "            if True:\n                rows.append", "отбор по шагам — без мусора"),
    ("_list(v.get(k))[:FUNNEL_MAX]", "_list(v.get(k))", "отбор по шагам — не больше 24 строк"),
    ("FUNNEL_MAX = 24 ", "FUNNEL_MAX = 25 ", "отбор по шагам — 24 строки (в коде)"),
    ("            extra = {k: x for k in _LEAD_EXTRA if (x := _f(w.get(k))) is not None}", "            extra = {k: w.get(k) for k in _LEAD_EXTRA if k in w}", "кандидат: умение и прочее — только числа"),
    ("**({\"twin\": twin[:66]} if isinstance(twin, str) and twin else {})", "**({\"twin\": twin} if twin else {})", "кандидат: «похож на» — только адрес-строка"),
    ('"top": top, **({"funnel": funnel} if funnel is not None else {}),', '"top": top,', "отбор по шагам — во вкладку"),
    ('    if v.get("td") in ("isolated", "cross"):', '    if v.get("td"):', "позиция бота: режим маржи — только известный"),
    ('    if not isinstance(h, dict) or _i(h.get("at")) <= 0:', '    if not isinstance(h, dict):', "рейтинг: история не догнана ни разу — без места"),
    ('if isinstance(p, dict) and _i(p.get("v")) >= 3 else None', 'if isinstance(p, dict) else None', "рейтинг: профиль прежнего вида — ROI нет"),
    ('or minus is None or closes <= 0 or not 0 <= wins <= closes', 'or minus is None or not 0 <= wins <= closes', "рейтинг: закрытий нет — без места"),
    ('or minus is None or closes <= 0 or not 0 <= wins <= closes', 'or minus is None or closes <= 0', "рейтинг: в плюс больше закрытий (порча) — без места"),
    ('            or plus < 0 or minus < 0:', '            or False:', "рейтинг: отрицательные плюсы или минусы (порча) — без места"),
    ('if pnl is not None and avg is not None and avg > 0 else None', 'if pnl is not None and avg is not None else None', "рейтинг: капитала не было — ROI нет"),
    ('"pf": round(plus / minus, 2) if minus > 0 else None', '"pf": round(plus / max(minus, 1.0), 2)', "рейтинг: минусов нет — профит-фактор ∞"),
    ('-math.inf if s["roi"] is None else float(s["roi"])', 'math.inf if s["roi"] is None else float(s["roi"])', "рейтинг: ROI нет — ниже всех"),
    ('math.inf if s["pf"] is None else float(s["pf"]))', '-math.inf if s["pf"] is None else float(s["pf"]))', "рейтинг: профит-фактор ∞ — выше всех"),
    ('    return sorted(rated, key=lambda r: (score[r["wallet"]], -val[r["wallet"]][0], -val[r["wallet"]][1]))', '    return sorted(rated, key=lambda r: score[r["wallet"]])', "рейтинг: равное место — выше винрейт"),
    ('    return sorted(rated, key=lambda r: (score[r["wallet"]], -val[r["wallet"]][0], -val[r["wallet"]][1]))', '    return sorted(rated, key=lambda r: -val[r["wallet"]][0])', "рейтинг: по среднему месту из трёх, а не по винрейту"),
    ('            r["perp"] = st', '            pass', "сохранённые: фьючерсы и место — во вкладку"),
    ('"minus", "fees", "volume", "liq")),', '"fees", "volume", "liq")),', "профиль: плюсы и минусы — во вкладку"),
]

def run(path: str, cmd: list[str], muts: list[tuple[str, str, str]]) -> list[str]:
    with open(path, encoding="utf-8") as f:
        src = f.read()
    alive: list[str] = []
    try:
        for a, b, name in muts:
            if src.count(a) != 1:
                sys.exit(f"мутация «{name}»: текст найден {src.count(a)} раз — обновите список")
            with open(path, "w", encoding="utf-8") as f:
                f.write(src.replace(a, b))
            try:
                killed = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300, check=False).returncode != 0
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


# Общий бюджет Hyperliquid сервера (wt_hl_budget.py) и свечи графика через
# него (whale_api.klines_hl): автоторговля — в первую очередь.
HB = [
    ("    reserve = min(RESERVE_MAX, max(RESERVE_MIN, 2 * auto_used)) if alive else 0", "    reserve = 0", "бюджет HL: резерв автоторговли"),
    ("    return min(SERVER_PER_MINUTE - reserve - (total - auto_used), SERVER_PER_MINUTE - total)",
     "    return SERVER_PER_MINUTE - reserve - (total - auto_used)", "бюджет HL: остальным — не больше остатка всего бюджета"),
    ("    alive = at <= now_ms and now_ms - at < ALIVE_MS", "    alive = at <= now_ms", "бюджет HL: служба молчит — резерва нет"),
    ("        if not (now_s - 60 < int(k) <= now_s and", "        if not (int(k) <= now_s and", "бюджет HL: окно — 60 секунд"),
    ("        if t is None or a is None or not 0 <= a <= t <= CELL_MAX:", "        if t is None or a is None:", "бюджет HL: порча ячейки — вон"),
    ("    return 20 + math.ceil(n / 60)", "    return 20", "бюджет HL: вес свечей — по их числу"),
    ("    if kind in LIGHT:\n        return 2", "    if False:\n        return 2", "бюджет HL: лёгкие запросы — вес 2"),
    ("    return got is not False", "    return True", "бюджет HL: нельзя — запроса нет"),
]
# Публичные запросы OKX сервера (wt_okx_budget.py): автоторговля — в первую очередь.
OKB = [
    ("    room = limit - (limit // 2 if alive and ep in TRADE_PATHS and not trade else 0)", "    room = limit",
     "учёт OKX: половина пути торговли — ей"),
    ("    alive = at <= now_ms and now_ms - at < ALIVE_MS", "    alive = at <= now_ms", "учёт OKX: служба молчит — места ей нет"),
    ("and now_s - WINDOW_S < int(k) <= now_s and", "and int(k) <= now_s and", "учёт OKX: окно — 2 секунды"),
    ("            if t is not None and a is not None and a <= t:", "            if t is not None and a is not None:", "учёт OKX: порча ячейки — вон"),
    ("    ok = bool(API_PATH.fullmatch(ep)) and (trade or used + 1 <= room)", "    ok = trade or used + 1 <= room", "учёт OKX: путь — по образцу"),
    ("        if time.monotonic() >= end:\n            return False", "        if True:\n            return False", "учёт OKX: место ждём"),
    ("        if got is not False:\n            break", "        if True:\n            break", "учёт OKX: нельзя — запроса нет"),
    ('    if not url.startswith(BASE + "/api/v5/"):', '    if "okx.com/api/v5/" not in url:', "учёт OKX: только публичный OKX"),
]
API = [
    ("    if ep is not None and not wt_okx_budget.take(ep):\n        return None", "    if False:\n        return None",
     "учёт OKX: get_json — через учёт"),
    ("    if not wt_hl_budget.take(payload):\n        return None", "    if False:\n        return None", "бюджет HL: hl_post — через учёт"),
    ("            if path == \"/api/klines-hl\":", "            if False:", "свечи графика — без подписи Telegram"),
    ("    if clean is None:\n        return 400", "    if False:\n        return 400", "свечи графика — только по образцу"),
    ("            or set(req) != {\"coin\", \"interval\", \"startTime\", \"endTime\"}:", "            or False:", "свечи графика — без лишних полей"),
    ("and 0 <= start < end <= int(time.time() * 1000) + 86_400_000):", "and 0 <= start < end):", "свечи графика — не из далёкого будущего"),
]


def main() -> int:
    env_py = [sys.executable, "-m", "unittest", "tests.test_autotrade", "tests.test_autotrade_contract"]
    both = ["sh", "-c", "node --test tests/autotrade.test.ts tests/autotrade.props.test.ts && " + " ".join(env_py)]
    # Контроль: на чистом коде тесты обязаны проходить — иначе каждая мутация
    # «убита» падением, которое было и без неё.
    if subprocess.run(both, cwd=ROOT, capture_output=True, timeout=300, check=False).returncode:
        print("тесты падают и без мутаций — проверка недействительна")
        return 2
    a1 = run(os.path.join(ROOT, "src", "lib", "autotrade.ts"), both, TS)
    a2 = run(os.path.join(ROOT, "wt_autotrade.py"), env_py, PY)
    hb_py = [sys.executable, "-m", "unittest", "tests.test_hl_budget", "tests.test_okx_budget"]
    a3 = run(os.path.join(ROOT, "wt_hl_budget.py"), hb_py, HB)
    a4 = run(os.path.join(ROOT, "whale_api.py"), hb_py, API)
    a5 = run(os.path.join(ROOT, "wt_okx_budget.py"), hb_py, OKB)
    alive = a1 + a2 + a3 + a4 + a5
    total = len(TS) + len(PY) + len(HB) + len(API) + len(OKB) - len(EQUIV)
    print(f"ИТОГ: убито {total - len(alive)} из {total}; выжили: {alive}")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
