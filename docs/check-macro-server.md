# Проверка макро-глобуса на сервере

Для Claude на сервере. Только смотри и докладывай: ничего не меняй, не
перезапускай, не правь файлы и настройки, без `sudo`, без `git pull`.
`/etc/whale-api.env` и переменные окружения службы не открывай и не выводи.
Python — только с `-B`, копии и скрипты — только во временном каталоге
`T=$(mktemp -d)`, в конце `rm -rf "$T"`. Наружу — по одному запросу к
каждому набору ОЭСР, Евростата и Всемирного банка (шаг 4).

Модуль: `wt_macro.py` (`/api/macro`, бесплатный). Пять показателей из трёх
источников (ОЭСР, Евростат, Всемирный банк, МОТ), своя модель — индекс страны
0–100 по норме страны и движению, цвет — по индексу. Устройство — README,
раздел «Макро-глобус».

## 1. Выкат

```bash
cd ~/WalletTracker && git log --oneline -1 && systemctl is-active whale-api nginx wt-autodeploy.timer
git log -1 --format='последний коммит *.py: %h %ci %s' -- ':(top,glob)*.py'
systemctl show whale-api -p ActiveEnterTimestamp -p NRestarts
grep -c '^macro_data = wt_macro.data$' whale_api.py
grep -c 'wt_macro.set_cache_dir(CACHE_DIR)' whale_api.py
ls html/assets | grep -c '^globe-'
grep -l 'wt-macro-v1' html/assets/*.js | wc -l | awk '{print ($1 > 0)}'
```

Ожидаю: коммит «Макро-глобус: …» или новее; службы active; whale-api запущена
ПОСЛЕ последнего коммита, менявшего `*.py` в корне; счётчики — 1, 1, 1, 1.
Выкат не пришёл — так и напиши и остальное не делай.

## 2. Журнал службы

```bash
journalctl -u whale-api --since -48h --no-pager | grep -E ' macro: ' | tail -n 40
journalctl -u whale-api --since -48h --no-pager | grep -E 'Traceback' -A3 | grep -B1 -A2 'wt_macro' | tail -n 20
```

Ожидаю: строк мало. Допустимо изредка: `sdmx.oecd.org: HTTP 429` или `5xx`,
`api.worldbank.org: … не уложился …` (Всемирный банк отвечает до 50 с, пока
ответ не в его кэше), `<набор>: рядов нет (0) — прошлые, снова через 30 мин`.
Тревога, если: `<набор>: рядов нет` каждые 30 минут больше суток (источник
переделал набор — нужен новый разбор), `… ответ больше … байт`, `копия рядов: …`, `сборка: …`,
Traceback со словом wt_macro. Строки — дословно, с временем.

## 3. Копия рядов на диске

```bash
F=$(find ~ /var/lib /srv /opt -name macro_src.json -path '*cache*' 2>/dev/null | head -n 1)
echo "файл: ${F:+есть}"; ls -l "$F" 2>&1 | awk '{print $5, $6, $7, $8}'
[ -n "$F" ] && python3 -B - "$F" <<'PY'
import json, sys, collections, time
s = json.load(open(sys.argv[1]))
ats = s.pop("_at", {})
for name, part in sorted(s.items()):
    inds = collections.Counter(k.split("|")[1] for k in part)
    last = max((max(int(m) for m in v) for v in part.values()), default=0)
    got = time.strftime("%Y-%m-%d %H:%M", time.gmtime(ats[name])) if name in ats else "—"
    print(f"{name:9} рядов {len(part):3}, показатели {dict(inds)}, последний месяц {last // 12}-{last % 12 + 1:02d}, скачан {got} UTC")
    if name.startswith("estat"):
        print("   страны Евростата:", " ".join(sorted({k.split("|")[0] for k in part})))
PY
```

Ожидаю: тринадцать наборов `estat_cpi estat_gdp estat_une ilo_une_m ilo_une_q
oecd_cli oecd_cpi oecd_gdp oecd_une wb_cpi wb_gdp wb_ip wb_une`, у каждого не
меньше 10 рядов (обычно десятки, у `wb_cpi` — больше сотни); последний месяц у
ОЭСР и Евростата — не старше трёх-четырёх месяцев от текущего, у Всемирного
банка и МОТ — пяти-шести (квартальные МОТ — до девяти). «Скачан» — не старше суток (наборы
перечитываются раз в 12 часов); набор, скачанный больше двух суток назад, —
источник молчит: найди его строку в журнале (шаг 2). У копии, записанной до
выпуска 31.12.2026, «скачан» — `—` (до первого перечитывания). Файл — около 2 МБ (10 лет истории). Страны Евростата — только
ЕС, ЕАСТ и кандидаты в ЕС: `USA`, `JPN`, `GBR`, `XKX` там быть не должно (их
данные Евростат разрешает только некоммерчески) — есть такие, напиши.

## 4. Источники сейчас (по одному запросу на набор)

```bash
T=$(mktemp -d) && cp ~/WalletTracker/wt_macro.py "$T/" && cd "$T" && timeout 600 python3 -B - <<'PY'
import time
import wt_macro as m
now = int(time.time())
for name, (url, parse) in m.SOURCES.items():
    t0 = time.monotonic()
    got = parse(m._fetch(url(now), m.PAGE_MAX))
    last = max((max(v) for v in got.values()), default=0)
    print(f"{name:9} рядов {len(got):3} (порог {m.SOURCE_MIN}), последний месяц {last // 12}-{last % 12 + 1:02d}, {time.monotonic() - t0:.0f} с")
    time.sleep(2)
PY
cd ~ && rm -rf "$T"
```

Ожидаю: у каждого набора рядов не меньше порога. Меньше или 0 — приложи
строку журнала (шаг 2) и напиши, какой набор.

## 5. Ответ без подписи (глобус бесплатный)

```bash
C=$(mktemp) && curl -s -w "\nкод: %{http_code}\n" "https://wallettracker.pl/api/macro" > "$C" 2>/dev/null || true
tail -n 1 "$C"; head -n -1 "$C" | python3 -B -c "
import json, sys, collections
r = json.load(sys.stdin)
c = r.get('countries') or {}
print('ok:', r.get('ok'), 'стран:', len(c), 'данные получены:', __import__('time').strftime('%Y-%m-%d %H:%M UTC', __import__('time').gmtime(r.get('at', 0))))
print('цвета:', dict(collections.Counter(x['c'] for x in c.values())))
print('показателей у страны:', dict(collections.Counter(len(x['i']) for x in c.values())))
print('фазы:', dict(collections.Counter(x.get('ph', '—') for x in c.values())))
print('с индексом:', sum('x' in x for x in c.values()), 'индекс от-до:', min((x['x'] for x in c.values() if 'x' in x), default=None), max((x['x'] for x in c.values() if 'x' in x), default=None))
print('источники:', dict(collections.Counter(i['s'] for x in c.values() for i in x['i'].values())))
u = c.get('USA', {})
print('США:', u.get('c'), u.get('x'), u.get('xl'), u.get('xm'), {k: (i['v'], i.get('n'), i['s']) for k, i in u.get('i', {}).items()})
"; rm -f "$C"
```

Сжатие и «304» (как у ETF и доминации):

```bash
H=$(mktemp) && curl -s -D "$H" -o /dev/null -H 'Accept-Encoding: gzip' "https://wallettracker.pl/api/macro"
grep -iE '^(content-encoding|etag|cache-control|content-length):' "$H"
E=$(grep -i '^etag:' "$H" | cut -d' ' -f2- | tr -d '\r')
curl -s -o /dev/null -w "повтор с той же копией: %{http_code}\n" -H "If-None-Match: $E" "https://wallettracker.pl/api/macro"; rm -f "$H"
```

Ожидаю: `content-encoding: gzip`, `etag: W/"…"`, `cache-control: private,
no-cache`, длина — около 10 КБ; повтор — `304`.

Ожидаю: код 200, `ok: True`, стран около 110–115, с индексом — около 87;
все четыре цвета встречаются; индекс — в пределах 20–80 (крайние 0 или 100 у
многих стран — подозрительно, напиши); источники — все четыре (`oecd`, `estat`,
`wb`, `ilo`; `ilo` — только у безработицы, например у Боливии); фаза (`up`, `slow`, `down`, `rec`) — у 15–20 стран (у остальных у
ОЭСР нет опережающего индикатора — `—`); у США норма инфляции — 2.0;
«данные получены» — не старше суток (это дата скачивания самого старого из
наборов, давших показатели: старше — какой-то источник молчит). Код 401/403 — выкат не
дошёл или nginx закрывает путь: напиши.

Сразу после выката (служба только что перезапущена) глобус обязан отвечать
странами из копии рядов на диске, а не «нет данных»:

```bash
systemctl show whale-api -p ActiveEnterTimestamp
curl -s -o /dev/null -w "время ответа: %{time_total} с, код %{http_code}\n" "https://wallettracker.pl/api/macro"
```

Ожидаю: если служба запущена меньше 3 минут назад — код 200, время ответа
меньше 8 с, в ответе страны (шаг 5). `{"ok": false, "error": "no_data"}`
в первые минуты после выката — напиши (копия рядов не прочиталась).

## 6. Тесты модуля на сервере

```bash
T=$(mktemp -d) && mkdir -p "$T/wt"
cp ~/WalletTracker/*.py "$T/wt/" && cp -r ~/WalletTracker/tests ~/WalletTracker/src ~/WalletTracker/tools ~/WalletTracker/LICENSE ~/WalletTracker/package.json "$T/wt/" 2>/dev/null
cd "$T/wt" && python3 --version
for t in test_macro_api test_macro_security test_macro_policy test_macro_fuzz; do
  echo "== $t"; env -u WHALE_API_KEY nice -n 19 timeout 600 python3 -B -m unittest "tests.$t" 2>&1 | tail -n 3
done
cd ~ && rm -rf "$T"
```

Ожидаю: у каждого — `OK`. `test_macro_fuzz` проверяет и приложение, если
есть `node` (нет его — эта часть пропускается, так и напиши).

## Отчёт

1. Выкат: коммит, время запуска службы, счётчики.
2. Журнал: строки `macro:` дословно с временем.
3. Вывод разбора копии целиком.
4. Вывод источников сейчас целиком.
5. Код ответа без подписи и разбор ответа (с индексом и источниками).
6. Итог каждого теста.

Отдельно — что не так; отдельно — что не проверено и почему. Номера чатов,
IP-адреса, ключи и почту не выводить.
