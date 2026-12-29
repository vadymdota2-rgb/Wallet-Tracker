# Проверка календаря событий на сервере

Для Claude на сервере. Только смотри и докладывай: ничего не меняй, не
перезапускай, не правь файлы и настройки, без `sudo`, без `git pull`.
`/etc/whale-api.env` и переменные окружения службы не открывай и не выводи
(там и `WT_SEC_UA` — контакт для SEC и BLS с почтой владельца: её не
печатать). Python — только с `-B`, копии и скрипты — только во временном
каталоге `T=$(mktemp -d)`, в конце `rm -rf "$T"`. Наружу — по одному запросу
к каждому источнику (шаг 4); BLS без контакта не отвечает — его не
спрашиваем, смотрим копию на диске.

Модуль: `wt_calendar.py` (`/api/calendar`, бесплатный — Премиум на него не
распространяется), только макро — из расписаний самих ведомств (ФРС, BLS,
BEA, Census, Минтруд США, ЕЦБ, Банки Японии, Канады, Австралии, Швейцарии).
ForexFactory, Nasdaq, отчёты компаний и Binance убраны 29.12.2026 (их
условия запрещают показ); в тот же день — Банк Англии, листинги OKX и Bybit,
экспирации опционов и CME, разлоки.
Устройство — README, раздел «Календарь событий».

## 1. Выкат

```bash
cd ~/WalletTracker && git log --oneline -1 && systemctl is-active whale-api nginx wt-autodeploy.timer
git log -1 --format='последний коммит *.py: %h %ci %s' -- ':(top,glob)*.py'
systemctl show whale-api -p ActiveEnterTimestamp -p NRestarts
grep -c '^calendar_data = wt_calendar.data$' whale_api.py
grep -c 'con.execute("DROP TABLE IF EXISTS cal_ev2")' whale_api.py
grep -c 'nfs.faireconomy.media\|api.nasdaq.com/api/calendar\|bapi/composite\|bankofengland\|okx.com\|bybit.com' wt_calendar.py
grep -c 'wt_calendar.set_options\|wt_calendar.set_unlocks\|def _cal_options' whale_api.py
python3 -B -c "import re; s=open('whale_api.py').read(); p=s[s.index('PAID_PATHS = frozenset('):]; print('calendar платный:', '\"calendar\"' in p[:p.index(') for p in')])"
grep -c 'location /xr/binance-www/' nginx.conf /etc/nginx/sites-enabled/* 2>/dev/null
grep -l 'wt-calendar-v2' html/assets/*.js | wc -l | awk '{print ($1 > 0)}'
```

Ожидаю: коммит «Календарь: бесплатный …» или новее; службы active; whale-api
запущена ПОСЛЕ последнего коммита, менявшего `*.py` в корне; счётчики — 1, 1,
0, 0, `calendar платный: False`, 0 у каждого конфига nginx, 1 (новая копия на
устройстве уже в собранном приложении). Выкат не пришёл — так и напиши и остальное не делай.

## 2. Журнал службы

```bash
journalctl -u whale-api --since -48h --no-pager | grep -E ' calendar: ' | tail -n 40
journalctl -u whale-api --since -48h --no-pager | grep -E ' calendar: ' | sed -E 's/.*calendar: ([^:(0-9]+).*/\1/' | sort | uniq -c | sort -rn | head
journalctl -u whale-api --since -48h --no-pager | grep -E 'Traceback' -A3 | grep -B1 -A2 'wt_calendar' | tail -n 20
```

Ожидаю: строк мало. Допустимо изредка: `<ведомство>: расписания нет … —
прошлое, снова через 15 мин`, `<хост>: HTTP 5xx`, `… не уложился …`. Строк про OKX, Bybit, Банк Англии,
опционы и разлоки после выката быть не должно — есть такие свежее времени
запуска службы — напиши (значит, работает старый код).
Тревога, если:
- `www.bls.gov: нет WT_SEC_UA` (контакта нет в окружении — значение не
  открывай, просто напиши) или `www.bls.gov: HTTP 403` постоянно;
- `<ведомство>: расписания нет (0 событий)` каждые 15 минут больше суток
  (ведомство переделало страницу — нужен новый разбор);
- `копия расписаний: …`, `сборка: …`;
- Traceback со словом wt_calendar.

Строки — дословно, с временем. Если в строке вдруг видна почта (`@`) — не
выводи её, напиши «в журнале почта».

## 3. Копия расписаний на диске

```bash
F=$(find ~ /var/lib /srv /opt -name calendar_sched.json -path '*cache*' 2>/dev/null | head -n 1); D=$(dirname "${F:-/nonexistent}")
echo "папка кэша: ${F:+$D}"; ls -l "$D"/calendar_sched.json 2>&1 | sed "s|$D/||"; ls "$D" 2>/dev/null | grep -E '^calendar_sched.*\.tmp$' | head
[ -n "$F" ] && python3 -B - "$F" <<'PY'
import json, sys, time
day = lambda t: time.strftime("%Y-%m-%d %H:%M", time.gmtime(t))
s = json.load(open(sys.argv[1]))
now = time.time()
for src, evs in sorted(s.items()):
    fut = sorted(e["t"] for e in evs if e["t"] > now)
    kinds = sorted({e.get("m", e["k"]) for e in evs})
    print(f"{src:7} событий {len(evs):3}, впереди {len(fut):3}, ближайшее {day(fut[0]) if fut else '—'} UTC, последнее {day(fut[-1]) if fut else '—'}", kinds)
PY
```

Ожидаю: файл есть, `*.tmp` нет; источники `bls bea census ecb boj boc rba snb fed`
— у каждого есть события впереди (у BLS, BEA, Census — на несколько
месяцев; ЕЦБ, банки Японии, Австралии, Швейцарии, ФРС — до конца года или
дальше; Банк Канады — ближайшие несколько решений). Строка `boe` может
остаться в копии от прежней версии, пока служба не перезаписала файл (раз в
6 ч) — модуль её не читает; через 6 ч после выката её быть не должно.
Источника нет или впереди пусто — приложи строки журнала по нему (шаг 2).

## 4. Источники сейчас против копии (по одному запросу)

```bash
T=$(mktemp -d) && cp ~/WalletTracker/wt_calendar.py "$T/" && cd "$T" && timeout 180 python3 -B - "$F" <<'PY'
import json, sys, time
import wt_calendar as c
saved = json.load(open(sys.argv[1]))
for name, (url, limit, parse) in c.SOURCES.items():
    if name == "bls":
        print("bls     не спрашиваем (контакт — только у службы)"); continue
    got = parse(c._fetch(url, limit) or b"")
    old = {(e["t"], e.get("m")) for e in saved.get(name, [])}
    new = {(e["t"], e.get("m")) for e in got}
    print(f"{name:7} сейчас {len(got):3}, в копии {len(old):3}, нового {len(new - old)}, пропало {len(old - new)}")
print("источники:", sorted(c.SOURCES), "хосты:", sorted(c.HOSTS))
PY
cd ~ && rm -rf "$T"
```

Ожидаю: у ведомств «сейчас» ≈ «в копии» (пара новых или пропавших — нормально:
ведомства уточняют даты; копия перечитывается раз в 6 ч). «сейчас 0» —
ведомство не ответило или переделало страницу: приложи строку журнала.
Источники — ровно `bea bls boc boj census ecb fed rba snb`, хосты — только
сайты этих ведомств (без bankofengland, okx, bybit).

## 5. Открыт ли без Премиума и что в ответе

```bash
C=$(mktemp) && curl -s -w "\nкод: %{http_code}\n" "https://wallettracker.pl/api/calendar" > "$C" 2>/dev/null || true
tail -n 1 "$C"; head -n -1 "$C" | python3 -B -c "
import json, sys, collections
r = json.load(sys.stdin)
it = r.get('items') or []
print('ok:', r.get('ok'), 'событий:', len(it))
print('виды:', dict(collections.Counter(e['k'] for e in it)))
print('источники:', dict(collections.Counter(e.get('src') for e in it if e['k'] == 'macro')))
print('страны:', sorted({e.get('cc') for e in it if e['k'] == 'macro'}))
"; rm -f "$C"
```

Ожидаю: код 200 (календарь бесплатный — без подписи тоже открыт), `ok: True`,
событий несколько десятков; виды — только `macro` и `fomc`; источники — из
`FED BLS BEA CENSUS DOL ECB BOJ BOC RBA SNB`; страны — из `AUD CAD CHF EUR JPY
USD`. Если код 401/403 — выкат не дошёл или nginx закрывает путь: напиши.
Если видны `cme`, `list`, `opt`, `unl`, `BOE` или `GBP` — работает старый
код: напиши.

## 6. Тесты модуля на сервере (Python, zoneinfo и OpenSSL как в бою)

Без сети, без настоящих баз и ключей — всё подменено в тестах. Часовые пояса
(`zoneinfo`) берутся из системы — на сервере они должны быть.

```bash
T=$(mktemp -d) && mkdir -p "$T/wt"
cp ~/WalletTracker/*.py "$T/wt/" && cp -r ~/WalletTracker/tests ~/WalletTracker/src ~/WalletTracker/tools "$T/wt/" 2>/dev/null
cd "$T/wt" && python3 --version && python3 -c "import ssl, zoneinfo; print(ssl.OPENSSL_VERSION); print(zoneinfo.ZoneInfo('America/New_York'))"
for t in test_calendar_api test_calendar_security test_calendar_policy test_calendar_fuzz test_disk_cache; do
  echo "== $t"; env -u WT_SEC_UA -u WHALE_API_KEY nice -n 19 timeout 600 python3 -B -m unittest "tests.$t" 2>&1 | tail -n 3
done
cd ~ && rm -rf "$T"
```

Ожидаю: у каждого — `OK`. `test_calendar_fuzz` проверяет и приложение,
если есть `node` (нет его — эта часть пропускается, так и напиши). Особенно важны на сервере:
`test_tls_minimum_does_not_depend_on_the_system` и
`test_bls_needs_a_contact_and_it_never_reaches_the_log`.

## Отчёт

1. Выкат: коммит, время запуска службы, счётчики.
2. Журнал: строки `calendar:` дословно с временем (без почты), счёт за двое суток.
3. Вывод разбора копии целиком.
4. Вывод сверки с источниками целиком.
5. Код ответа без подписи и разбор ответа (виды, источники, страны).
6. Версии Python и OpenSSL, часовой пояс, итог каждого теста.

Отдельно — что не так; отдельно — что не проверено и почему. Номера чатов,
IP-адреса, ключи и почту не выводить.
