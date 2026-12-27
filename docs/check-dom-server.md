# Проверка доминации и альтсезона на сервере

Для Claude на сервере. Только смотри и докладывай: ничего не меняй, не
перезапускай, не правь файлы и настройки, без `sudo`, без `git pull`.
Ключи, `/etc/whale-api.env` и переменные окружения службы не открывай и не
выводи (ключ CoinMarketCap — `CMC_API_KEY` — тоже). Python — только с `-B`,
копии и скрипты — только во временном каталоге `T=$(mktemp -d)`, в конце
`rm -rf "$T"`. Наружу — ничего: ни Hyperliquid, ни CoinMarketCap не
спрашиваются (кредиты CoinMarketCap не тратятся); всё — по копиям на диске
и пересчётом в копии модуля.

Модули: `wt_dom.py` (`/api/dom`) — индекс альтсезона, ширина роста, сила
альтов и ETH/BTC своим счётом по дневным свечам Hyperliquid; `wt_mcap.py`
(`/api/mcap`) — доминация и капитализация по официальному API
CoinMarketCap. Оба — только Премиум. Устройство — README, раздел «Доминация
и альтсезон».

## 1. Выкат

```bash
cd ~/WalletTracker && git log --oneline -1 && systemctl is-active whale-api nginx wt-autodeploy.timer
git log -1 --format='последний коммит *.py: %h %ci %s' -- ':(top,glob)*.py'
systemctl show whale-api -p ActiveEnterTimestamp -p NRestarts
grep -c "^def _counted(px: dict\[str, dict\[int, Candle\]\]) -> dict\[str, Json\] | None:" wt_dom.py
grep -c '        _log(f"Hyperliquid: HTTP {e.code}")' wt_dom.py
grep -c '        _log(f"сеть: {type(e).__name__}")' wt_mcap.py
grep -c "^TOP = 100$" wt_dom.py
grep -c "    wt_dom.HL_TAKE = wt_hl_budget.take" whale_api.py
grep -c "    wt_mcap.set_cache_dir(CACHE_DIR)" whale_api.py
grep -c "wt_fng.set_backup(wt_dom.btc_closes)" whale_api.py
```

Ожидаю: коммит «Доминация, жёсткая ревизия…» или новее; службы active;
whale-api запущена ПОСЛЕ последнего коммита, менявшего `*.py` в корне
(автовыкат перезапускает службу только на них); все семь счётчиков — 1.
Выкат не пришёл — так и напиши и остальное не делай.

## 2. Журнал службы

```bash
journalctl -u whale-api --since -48h --no-pager | grep -E ' (dom|mcap): ' | tail -n 40
journalctl -u whale-api --since -48h --no-pager | grep -E ' (dom|mcap): ' | sed -E 's/.*(dom|mcap): ([^:0-9]+).*/\1: \2/' | sort | uniq -c | sort -rn | head
journalctl -u whale-api --since -48h --no-pager | grep -E 'Traceback' -A3 | grep -B1 -A2 -E 'wt_dom|wt_mcap' | tail -n 20
```

Ожидаю: строк мало. Допустимо изредка: `dom: Hyperliquid: 429, пауза 60 с`
(лимит общий с ботом и автоторговлей), единичные `dom: Hyperliquid: HTTP …`
или `… OSError: …`, `mcap: HTTP 429`. Тревога, если:
- `dom: Hyperliquid: нет списка монет` или `dom: расчёт: …` — больше пары
  раз за сутки;
- `dom: Hyperliquid: 429 не проходит` каждый день (обход не успевает);
- `mcap: HTTP 401` или `403` (ключ не принят), `mcap: дневной бюджет
  кредитов исчерпан`, `mcap: сеть: …` подряд;
- `копия на диске: …`, `сборка: …`, `фон не запущен` у любого из двух;
- Traceback со словом wt_dom или wt_mcap.

Строки — дословно, с временем (ключа в них нет и быть не может — модуль его
не пишет; если вдруг увидишь что-то похожее на ключ — не выводи, напиши
«похоже на ключ в журнале»).

## 3. Копии на диске: то, что видят люди

```bash
D=$(dirname "$(find ~ /var/lib /srv /opt -name dom_px.json 2>/dev/null | head -n 1)"); echo "папка кэша: ${D:-не найдена}"
[ -n "$D" ] && ls -l "$D"/dom.json "$D"/dom_px.json "$D"/mcap.json "$D"/mcap_hist.json "$D"/mcap_spent.json 2>&1 | sed "s|$D/||"
[ -n "$D" ] && ls "$D" | grep -E '^(dom|mcap).*\.tmp$' | head
```

Ожидаю: все пять файлов есть; `dom_px.json` — несколько мегабайт, обновлён
сегодня после 00:00 UTC; `mcap.json` — моложе 1–2 часов; `*.tmp` нет.

## 4. Альтсезон: пересчёт по копии свечей (в копии модуля, без сети)

```bash
T=$(mktemp -d) && cp ~/WalletTracker/wt_dom.py "$T/" && cd "$T" && timeout 300 python3 -B - "$D" <<'PY'
import json, sys, time
import wt_dom as m
day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
m.set_cache_dir(sys.argv[1])
px = m._px_load()                       # только чтение копии
saved = m._file_load("dom.json") or {}
print("монет со свечами:", len(px), "дней у BTC:", len(px.get("BTC", {})), "последний:", day(max(px["BTC"])))
r = m.compute(px)
print("пересчёт: последний день", day(r["rows"][-1][0]), "индекс", r["rows"][-1][1], "корзина", r["rows"][-1][5],
      "tiers", r["tiers"], "btc90", r["btc90"])
up = sum(1 for c in r["coins"] if c[1] > r["btc90"])
print("обогнали по списку:", up, "из", len(r["coins"]), "— должно совпасть с индексом")
idx = [x for x in r["rows"] if x[1] is not None]
print("индекс с", day(idx[0][0]), "сила с", day(next(x[0] for x in r["rows"] if x[2] is not None)),
      "ETH/BTC с", day(next(x[0] for x in r["rows"] if x[3] is not None)))
same = saved.get("rows") == r["rows"] and saved.get("coins") == r["coins"] and saved.get("tiers") == r["tiers"]
print("ответ на диске (что видят люди) == пересчёт:", same, "| собран", round((time.time() - saved.get("at", 0)) / 3600, 1), "ч назад")
names = " ".join(c[0] for c in r["coins"])
print("корзина:", names)
PY
cd ~ && rm -rf "$T"
```

Ожидаю: монет — около 230; последний день — вчера (UTC); индекс от 0 до
100, корзина — 100; «обогнали по списку» = индексу; индекс — с 2023-08-01,
сила — с 2023-07-22, ETH/BTC — с 2020-08-19; «ответ на диске == пересчёт:
True», собран меньше 24 ч назад (новый день — после 00:00 UTC). В корзине —
только криптомонеты: нет PAXG, USTC, NFTI, стейблкоинов (USDC, USDT, USDE и
т. п.). Для сверки по смыслу — индекс CoinMarketCap обычно выше на
несколько пунктов, в резкие падения — до 20 (это нормально, см. «Как
читать»); больше 25 пунктов — напиши оба числа.

## 5. Доминация: копии ответа и истории CoinMarketCap

```bash
cd ~ && python3 -B - "$D" <<'PY'
import json, sys, time
D = sys.argv[1]
day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
m = json.load(open(f"{D}/mcap.json"))
print("ответ: BTC", m["btc"], "ETH", m["eth"], "альты", m["alt"], "без стейблов", m["alt_ns"], "USDT", m["usdt"])
print("капитализация, $:", m["cap"], "| собран", round((time.time() - m["at"]) / 60), "мин назад")
print("проверки: BTC+альты=100:", abs(m["btc"][0] + m["alt"][0] - 100) <= 0.02,
      "| BTC+ETH<=100:", m["btc"][0] + m["eth"][0] <= 100,
      "| USDT<=100-BTC:", m["usdt"] is None or m["usdt"] <= 100 - m["btc"][0],
      "| вчера есть:", m["btc"][1] is not None, m["cap"][1] is not None)
h = json.load(open(f"{D}/mcap_hist.json"))
rows = h["v"]
print("история: дней", len(rows), "с", day(rows[0][0]), "по", day(rows[-1][0]),
      "| получена", round((time.time() - h["at"]) / 3600, 1), "ч назад",
      "| первый день с ETH:", day(next(r[0] for r in rows if r[3] is not None)))
print("кредиты сегодня:", json.load(open(f"{D}/mcap_spent.json")))
PY
```

Ожидаю: доли правдоподобны (BTC — десятки процентов), все проверки — True;
собран меньше 60–70 минут назад. «Вчера есть: True True» — если `False` у
капитализации, CoinMarketCap не прислал вчерашнюю (экран тогда пишет «—» в
«за сутки», дайджест капитализацию не берёт) — напиши. История: если
начинается около года назад — у ключа бесплатный план (по документации
CoinMarketCap Basic даёт год истории), экран тогда показывает только срок
«1г»; если с 2013-04-28 — план шире. Обновлена меньше 12–15 ч назад.
Кредиты сегодня — до ~150 (предел модуля — 400 в сутки).

## 6. Закрыто ли без Премиума

```bash
for p in dom mcap; do curl -s -o /dev/null -w "$p без подписи: %{http_code}\n" "https://wallettracker.pl/api/$p"; done
```

Ожидаю: не 200 (401 или 403) у обоих.

## 7. Тесты модулей на сервере (Python и OpenSSL как в бою)

Без сети, без настоящих баз и ключей — всё подменено в тестах.

```bash
T=$(mktemp -d) && mkdir -p "$T/wt"
cp ~/WalletTracker/*.py "$T/wt/" && cp -r ~/WalletTracker/tests ~/WalletTracker/src ~/WalletTracker/tools "$T/wt/"
cd "$T/wt" && python3 --version && python3 -c "import ssl; print(ssl.OPENSSL_VERSION)"
for t in test_dom test_dom_fuzz test_dom_http test_dom_policy test_mcap test_mcap_fuzz; do
  echo "== $t"; env -u CMC_API_KEY -u WHALE_API_KEY nice -n 19 timeout 600 python3 -B -m unittest "tests.$t" 2>&1 | tail -n 3
done
cd ~ && rm -rf "$T"
```

Ожидаю: у каждого — `OK` (`OK (skipped=…)` можно). Особенно важны на
сервере: `test_tls_minimum_does_not_depend_on_the_system` (у обоих модулей)
и `test_key_never_reaches_the_log_or_the_answer`.

## Отчёт

1. Выкат: коммит, время запуска службы, счётчики.
2. Журнал: строки `dom:` и `mcap:` дословно с временем, счёт за двое суток.
3. Файлы кэша: размеры и время.
4. Вывод пересчёта альтсезона целиком.
5. Вывод разбора доминации целиком (план CoinMarketCap — по длине истории).
6. Коды ответов без подписи.
7. Версии Python и OpenSSL, итог каждого теста.

Отдельно — что не так; отдельно — что не проверено и почему. Номера чатов,
IP-адреса, ключи не выводить.
