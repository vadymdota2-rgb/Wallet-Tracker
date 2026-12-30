# Проверка макро-глобуса на сервере

Для Claude на сервере. Только смотри и докладывай: ничего не меняй, не
перезапускай, не правь файлы и настройки, без `sudo`, без `git pull`.
`/etc/whale-api.env` и переменные окружения службы не открывай и не выводи.
Python — только с `-B`, копии и скрипты — только во временном каталоге
`T=$(mktemp -d)`, в конце `rm -rf "$T"`. Наружу — по одному запросу к
каждому набору ОЭСР (шаг 4).

Модуль: `wt_macro.py` (`/api/macro`, бесплатный). Шесть показателей ОЭСР по
странам и цвет страны по их тренду. Устройство — README, раздел «Макро-глобус».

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
`… не уложился …`, `<набор>: рядов нет (0) — прошлые, снова через 30 мин`.
Тревога, если: `<набор>: рядов нет` каждые 30 минут больше суток (ОЭСР
переделала набор — нужен новый разбор), `копия рядов: …`, `сборка: …`,
Traceback со словом wt_macro. Строки — дословно, с временем.

## 3. Копия рядов на диске

```bash
F=$(find ~ /var/lib /srv /opt -name macro_src.json -path '*cache*' 2>/dev/null | head -n 1)
echo "файл: ${F:+есть}"; ls -l "$F" 2>&1 | awk '{print $5, $6, $7, $8}'
[ -n "$F" ] && python3 -B - "$F" <<'PY'
import json, sys, collections
s = json.load(open(sys.argv[1]))
for name, part in sorted(s.items()):
    inds = collections.Counter(k.split("|")[1] for k in part)
    last = max((max(int(m) for m in v) for v in part.values()), default=0)
    print(f"{name:5} рядов {len(part):3}, показатели {dict(inds)}, последний месяц {last // 12}-{last % 12 + 1:02d}")
PY
```

Ожидаю: наборы `cpi gdp stes une`, у каждого десятки рядов, последний месяц —
не старше трёх-четырёх месяцев от текущего (ОЭСР публикует с задержкой).

## 4. ОЭСР сейчас (по одному запросу на набор)

```bash
T=$(mktemp -d) && cp ~/WalletTracker/wt_macro.py "$T/" && cd "$T" && timeout 300 python3 -B - <<'PY'
import collections, time
import wt_macro as m
now = int(time.time())
for name, (url, pick) in m.SOURCES.items():
    got = m.parse_csv(m._fetch(f"{url}?startPeriod={m._since(now)}&format=csv", m.PAGE_MAX), pick)
    print(f"{name:5} рядов {len(got):3} (порог {m.SOURCE_MIN[name]})")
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
print('ok:', r.get('ok'), 'стран:', len(c))
print('цвета:', dict(collections.Counter(x['c'] for x in c.values())))
print('показателей у страны:', dict(collections.Counter(len(x['i']) for x in c.values())))
print('фазы:', dict(collections.Counter(x.get('ph', '—') for x in c.values())))
print('США:', c.get('USA', {}).get('c'), sorted(c.get('USA', {}).get('i', {})))
"; rm -f "$C"
```

Ожидаю: код 200, `ok: True`, стран 40–48; все четыре цвета встречаются (или
почти все); у большинства стран 4–6 показателей; фаза (`up`, `slow`, `down`,
`rec`) — у 15–20 стран (у остальных у ОЭСР нет опережающего индикатора — `—`). Код 401/403 — выкат не
дошёл или nginx закрывает путь: напиши.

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
4. Вывод ОЭСР сейчас целиком.
5. Код ответа без подписи и разбор ответа.
6. Итог каждого теста.

Отдельно — что не так; отдельно — что не проверено и почему. Номера чатов,
IP-адреса, ключи и почту не выводить.
