# Проверка перекосов фандинга на сервере

Для Claude на сервере. Только смотри и докладывай: ничего не меняй, не
перезапускай, не правь файлы и настройки, без `sudo`, без `git pull`.
Ключи, `/etc/whale-api.env` и переменные окружения службы не открывай и не
выводи. Python — только с `-B`, копии и скрипты — только во временном
каталоге `T=$(mktemp -d)`, в конце `rm -rf "$T"`. Наружу — только те же
запросы к биржам, что делает сам модуль раз в 10 минут (три биржи, ~0,8 МБ).

Модуль — `wt_fund.py`: доски Hyperliquid, dYdX и Lighter (только
децентрализованные биржи), листание и поиск монеты `/api/fund`, дайджест.
Устройство и правила — README, раздел «Фандинг».

## 1. Выкат

```bash
cd ~/WalletTracker && git log --oneline -1 && systemctl is-active whale-api nginx wt-autodeploy.timer
git log -1 --format='последний коммит *.py: %h %ci %s' -- ':(top,glob)*.py'
systemctl show whale-api -p ActiveEnterTimestamp -p NRestarts
grep -c 'VENUES = ("hl", "dydx", "lighter")' wt_fund.py
grep -c '_PULL = {"hl": _hl, "dydx": _dydx, "lighter": _lighter}' wt_fund.py
grep -c "def find(q: object)" wt_fund.py
grep -c "    if not box:" wt_fund.py
grep -c "        _watch(sock, end)" wt_fund.py
grep -c 'm.get("status") == "active"' wt_fund.py
grep -c 'funding = take("funding", load_funding, {}, True)' whale_api.py
grep -c "def _dg_fund(boards: dict) -> dict:" whale_api.py
grep -c "def hourly() -> str | None:" wt_fund.py
ls -l html/coins/venues/
```

Ожидаю: коммит «Фандинг: часовая сводка в журнал…» или новее; службы
active; whale-api запущена ПОСЛЕ последнего коммита, менявшего `*.py` в
корне (автовыкат перезапускает службу только на них — коммиты без `*.py`
перезапуска не требуют); все девять счётчиков — 1; в `html/coins/venues/` — `hyperliquid.png`, `dydx.svg`, `lighter.png`, а
`paradex.png` нет. Выкат не пришёл — так и напиши и остальное не делай.

## 2. Журнал службы: что пишет модуль

```bash
journalctl -u whale-api --since -3h --no-pager | grep -E 'fund: |\[api\] фандинг' | grep -v 'фандинг за' | tail -n 40
journalctl -u whale-api --since -24h --no-pager | grep -E 'fund: ' | sed -E 's/.*fund: ([a-z]+|[a-z.]+): .*/\1/' | sort | uniq -c
journalctl -u whale-api --since -3h --no-pager | grep -E 'Traceback' -A3 | tail -n 20
```

Ожидаю: строк `fund:` мало или нет совсем (модуль пишет только при сбое
биржи). Допустимо изредка — `<биржа>: нет свежих ставок; прошлая доска
остаётся (до часа)` вместе со строкой причины; `…; доски нет` — сразу после
запуска службы или если биржа молчит больше часа. Тревога, если:
- одна биржа сбоит каждый круг (десятки строк за сутки);
- есть `DNS …: не ответил`, `прошлый опрос ещё идёт`, `поток не запустился`;
- есть `ответ больше … байт` (биржа выросла сверх предела);
- есть Traceback со словом fund.

Строки — дословно, с временем.

## 3. Опрос жив: часовая сводка модуля

Имена потоков (`fund-hl` и др.) ОС на Python 3.13 не видит — в `/proc` все
потоки службы зовутся `python3`, и короткий круг (меньше секунды) в строке
нагрузки уходит в «завершившиеся». Поэтому модуль сам раз в час пишет
строку сводки:

```bash
journalctl -u whale-api --since -3h --no-pager | grep '\[api\] фандинг за' | tail -n 3
```

Ожидаю: строка каждый час (первая — через час после запуска службы), вида
`[api] фандинг за 60 мин: кругов 6; ответили: hl 6, dydx 6, lighter 6;
строк в досках: hl 17x, dydx N, lighter 20x`. Кругов — 6 в час (раз в 10
минут). Тревога, если строки нет дольше полутора часов после запуска
(поток опроса умер), кругов меньше 5, у биржи «ответили» меньше кругов два
часа подряд или у доски 0 строк. Служба запущена меньше часа назад — так и
напиши, пункт не считается.

## 4. Тот же круг опроса — отдельным процессом (копия модуля)

```bash
T=$(mktemp -d) && cp ~/WalletTracker/wt_fund.py "$T/" && cd "$T" && timeout 120 python3 -B - <<'PY'
import time, wt_fund as wf
t = time.time(); n = wf.pull_all(); took = time.time() - t
first, cnt = wf.boards()
print(f"ответили {n} из {len(wf.VENUES)} за {took:.1f} с; строк: {cnt}")
for ex in wf.VENUES:
    rows = wf.full().get(ex, [])
    top = [(r["sym"], round(r["day"], 3)) for r in rows[:3]]
    now = int(time.time())
    bad = [r["sym"] for r in rows if not (0 < abs(r["rate"]) <= 5 and 1 <= r["per"] <= 24 and r["next"] in (0, (now // 3600 + 1) * 3600))]
    small = sum(1 for r in rows if r["oi"] < 250e3 and r["vol"] < 1e6)
    print(f"{ex:>8}: {len(rows)} строк, крайние {top}, с малым оборотом {small}, сомнительных {len(bad)} {bad[:5]}")
code, body = wf.find("btc")
print("поиск btc:", code, [(r["sym"], r["ex"], round(r["day"], 4)) for r in body.get("rows", [])][:6])
print("поиск <b>:", wf.find("<b>"))
print("страница hl 20..25:", wf.page("hl", "20", "5")[0], len(wf.page("hl", "20", "5")[1]["rows"]))
PY
cd ~ && rm -rf "$T"
```

Ожидаю: ответили 3 из 3 меньше чем за 5 с. Строк у Hyperliquid — около
150–200, у Lighter — около 200, у dYdX — единицы (у неё сейчас около 20
действующих рынков, у многих ставка ровно 0, такие строки не перекос).
Монеты с малым оборотом есть (правило владельца 20.12.2026 — их не
отсеиваем). Сомнительных — 0. Поиск `btc` — BTC на всех трёх биржах,
первыми; `<b>` — `(400, {'ok': False, 'error': 'bad_q'})`; страница — 200 и
5 строк. Если какая-то биржа не ответила — запусти скрипт ещё раз и приложи
строки `fund:` из вывода.

## 5. Закрыто ли без Премиума и отдаются ли значки

```bash
curl -s -o /dev/null -w "fund без подписи: %{http_code}\n" "https://wallettracker.pl/api/fund?ex=hl"
curl -s -o /dev/null -w "поиск без подписи: %{http_code}\n" "https://wallettracker.pl/api/fund?q=btc"
for f in hyperliquid.png dydx.svg lighter.png paradex.png; do
  curl -s -o /dev/null -w "$f: %{http_code} %{content_type} %{size_download} байт\n" "https://wallettracker.pl/coins/venues/$f"
done
```

Ожидаю: `/api/fund` без подписи Telegram — не 200 (401 или 403): ни одной
строки чужому. Значки — 200 и `image/png` / `image/svg+xml`, 1–8 КБ;
`paradex.png` — 404 (Paradex убран: их условия запрещают).

## 6. Тесты модуля на сервере (Python и OpenSSL как в бою)

Без сети, без настоящих баз и ключей — всё подменено в тестах.

```bash
T=$(mktemp -d) && mkdir -p "$T/wt/html/coins"
cp ~/WalletTracker/*.py "$T/wt/" && cp -r ~/WalletTracker/tests ~/WalletTracker/src ~/WalletTracker/tools "$T/wt/"
cp -r ~/WalletTracker/html/coins/venues "$T/wt/html/coins/"
cd "$T/wt" && python3 --version && python3 -c "import ssl; print(ssl.OPENSSL_VERSION)"
for t in test_fund_api test_fund_security test_fund_policy test_fund_fuzz; do
  echo "== $t"; env -u WHALE_API_KEY nice -n 19 timeout 300 python3 -B -m unittest "tests.$t" 2>&1 | tail -n 3
done
cd ~ && rm -rf "$T"
```

Ожидаю: у каждого — `OK` (у test_fund_api — `OK (skipped=…)` можно; у
test_fund_fuzz без node часть договора пропускается — так и напиши).
Особенно важны на сервере: `test_tls_minimum_does_not_depend_on_the_system`
(TLS не ниже 1.2 на OpenSSL Debian) и `test_opener_checks_certificates_and_has_no_redirects`.

## Отчёт

1. Выкат: коммит, время запуска службы, счётчики.
2. Журнал: строки `fund:` дословно с временем, счёт по биржам за сутки.
3. Строки `[api] фандинг за …` дословно с временем.
4. Вывод скрипта круга целиком.
5. Коды ответов и значки.
6. Версии Python и OpenSSL, итог каждого теста.

Отдельно — что не так; отдельно — что не проверено и почему. Номера чатов,
IP-адреса, ключи не выводить.
