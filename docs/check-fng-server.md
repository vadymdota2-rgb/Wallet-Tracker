# Проверка «Страха и жадности» на сервере

Для Claude на сервере. Только смотри и докладывай: ничего не меняй, не
перезапускай, не правь файлы и настройки, без `sudo`, без `git pull`.
Ключи, `/etc/whale-api.env` и переменные окружения службы не открывай и не
выводи. Python — только с `-B`, копии и скрипты — только во временном
каталоге `T=$(mktemp -d)`, в конце `rm -rf "$T"`. Наружу — только те же
три запроса, что делает сам модуль (индекс alternative.me ~0,3 МБ, история
цен mempool.space ~1,1 МБ, текущая цена — сотня байт), и только один раз.

Модуль — `wt_fng.py`: индекс alternative.me за все дни с 1.02.2018 и цена
BTC в те же дни (mempool.space, запасная — Hyperliquid), ответ `/api/fng`
(только Премиум), копия ответа на диске, дайджест. Разметку истории цен
(свеча или цена в момент) модуль определяет по самим данным: mempool.space
её уже менял (декабрь 2026).

## 1. Выкат

```bash
cd ~/WalletTracker && git log --oneline -1 && systemctl is-active whale-api nginx wt-autodeploy.timer
git log -1 --format='последний коммит *.py: %h %ci %s' -- ':(top,glob)*.py'
systemctl show whale-api -p ActiveEnterTimestamp -p NRestarts
grep -c "def _spans(raw: Mapping\[int, float\]) -> tuple\[int, int\]:" wt_fng.py
grep -c "def _cut(raw: Mapping\[int, float\]) -> int:" wt_fng.py
grep -c "    thu, day = _spans(raw)" wt_fng.py
grep -c "^VOTE_MAX = 0.02$" wt_fng.py
grep -c 'FNG_URL = "https://api.alternative.me/fng/?limit=0&format=json"' wt_fng.py
grep -c "wt_fng.set_backup(wt_dom.btc_closes)" whale_api.py
grep -c "wt_fng.set_live_backup(_fng_btc_now)" whale_api.py
grep -c "wt_fng.set_cache_dir(CACHE_DIR)" whale_api.py
```

Ожидаю: коммит «Страх и жадность: …» этой ревизии или новее; службы
active; whale-api запущена ПОСЛЕ последнего коммита, менявшего `*.py` в
корне (автовыкат перезапускает службу только на них); все восемь
счётчиков — 1. Выкат не пришёл — так и напиши и остальное не делай.

## 2. Журнал службы: что пишет модуль

```bash
journalctl -u whale-api --since -24h --no-pager | grep -E 'fng: ' | tail -n 40
journalctl -u whale-api --since -24h --no-pager | grep -E 'fng: ' | sed -E 's/.*fng: ([^:]+):.*/\1/' | sort | uniq -c
journalctl -u whale-api --since -24h --no-pager | grep -E 'Traceback' -A3 | grep -B1 -A2 fng | tail -n 20
```

Ожидаю: строк `fng:` мало или нет совсем (модуль пишет только при сбое).
Допустимо изредка — сбой одного источника (`mempool.space: …`,
`api.alternative.me: …`) с причиной. Тревога, если:
- `alternative.me: нет индекса` или `mempool.space: нет истории цен` чаще
  раза в час или подряд;
- `alternative.me: последний день раньше, чем в прошлом ответе`;
- `сборка: …` (непредвиденная ошибка), `фон не запущен`, `копия на диске: …`;
- `ответ больше … байт` (источник вырос сверх предела);
- Traceback со словом fng.

Строки — дословно, с временем.

## 3. Ответ, который видят люди: копия на диске

Модуль после каждой сборки пишет ответ `/api/fng` в `fng_days.json` в папке
кэша службы — это ровно то, что получает приложение.

```bash
F=$(find ~ /var/lib /srv /opt -name fng_days.json 2>/dev/null | head -n 1); echo "копия: ${F:-не найдена}"
[ -n "$F" ] && ls -l "$F" "$F".*.tmp 2>/dev/null
[ -n "$F" ] && python3 -B - "$F" <<'PY'
import json, sys, time
r = json.load(open(sys.argv[1]))
d = r["days"]
day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
now = time.time()
print("ok", r["ok"], "дней", len(d), "с", day(d[0][0]), "по", day(d[-1][0]), "собран", round((now - r["at"]) / 60), "мин назад")
print("сегодня:", d[-1], "вчера:", d[-2])
print("без цены:", sum(1 for x in d if not x[2]), "≈ (досчитано):", sum(1 for x in d if x[3] & 1),
      "до", day(max([x[0] for x in d if x[3] & 1] or [0])), "пропуск индекса:", [day(x[0]) for x in d if x[3] & 2],
      "Hyperliquid:", sum(1 for x in d if x[3] & 4))
by = {day(x[0]): x for x in d}
for k in ("2018-02-07", "2020-12-30", "2021-11-10", "2022-11-08", "2024-03-13", "2025-10-05"):
    print("закрытие", k, by[k][2], "флаги", by[k][3])
PY
```

Ожидаю: `ok True`, дней — около 3250 и больше (с 2018-02-01 по сегодня или
вчера: alternative.me публикует индекс после 00:00 UTC), собран не больше
30–40 минут назад; `*.tmp` рядом нет. Без цены — 0 (или 1 — сегодняшний,
если mempool.space и Hyperliquid молчат); ≈ — 1366, последний такой день —
2022-12-22; пропуск индекса — `2018-04-14`, `2018-04-15`, `2018-04-16`,
`2024-10-26`; Hyperliquid — 0 или единицы.
Закрытия — все шесть точные (флаги 0) и как у бирж в тот день (сверено с
Bitstamp, допуск 1 %): 2018-02-07 — ~7 550, 2020-12-30 — ~28 880,
2021-11-10 — ~64 950, 2022-11-08 — ~18 550, 2024-03-13 — ~73 100,
2025-10-05 — ~123 500. Если 2018-02-07 ~10 100 или 2020-12-30 ~23 200 —
цены снова на неделю не там (модуль не узнал разметку): тревога, приложи
вывод шага 4.

## 4. Та же сборка — отдельным процессом (копия модуля)

```bash
T=$(mktemp -d) && cp ~/WalletTracker/wt_fng.py "$T/" && cd "$T" && timeout 120 python3 -B - <<'PY'
import json, time, wt_fng as m
day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
t0 = time.time()
got = m._json(m.HIST_URL, m.HIST_MAX)
raw = {}
for p in (got or {}).get("prices", []):
    t, v = m._whole(p.get("time")), m._real(p.get("USD"))
    if t >= m.START - m.GAP_MAX - m.WEEK and m.PX_MIN < v < m.PX_MAX:
        raw.setdefault(t, v)
print("точек истории:", len(raw), "за", round(time.time() - t0, 1), "с")
thu, d = m._spans(raw)
cut = m._cut(raw)
print("разметка: четверг +", thu // 86400, "дн.; день +", d // 86400, "дн.; дневные свечи среди часов — до", day(cut) if cut else "нет")
pts = {}
for t, v in raw.items():
    w = m._when(t, raw, thu, d, cut)
    if w <= m._now() + m.MAX_FUTURE:
        pts.setdefault(w, v)
# История уже скачана — сборка второй раз её не просит (берёт из памяти модуля).
m._st.ts = sorted(pts); m._st.px = [pts[t] for t in m._st.ts]; m._st.px_at = time.monotonic()
r = m.build()
print("ok", r["ok"], "дней", len(r.get("days", [])), "последний", r["days"][-1] if r.get("ok") else r)
PY
cd ~ && rm -rf "$T"
```

Ожидаю: точек истории — 35 000 и больше (на 27.12.2026 — 35 656, растёт на ~24 в сутки) меньше чем за 10 с; разметка
`четверг + 0 дн.; день + 1 дн.; … до 2023-02-27`; `ok True`, дней — как в
шаге 3, последний день — тот же индекс и цена в пределах 1–2 % (цена идёт).
Другая разметка (например, `четверг + 7`) — не ошибка сама по себе
(mempool.space мог снова её сменить), но напиши это первой строкой отчёта.

## 5. Закрыто ли без Премиума

```bash
curl -s -o /dev/null -w "fng без подписи: %{http_code}\n" "https://wallettracker.pl/api/fng"
```

Ожидаю: не 200 (401 или 403) — индекс с ценами только подписчикам.

## 6. Тесты модуля на сервере (Python и OpenSSL как в бою)

Без сети, без настоящих баз и ключей — всё подменено в тестах.

```bash
T=$(mktemp -d) && mkdir -p "$T/wt"
cp ~/WalletTracker/*.py "$T/wt/" && cp -r ~/WalletTracker/tests ~/WalletTracker/src ~/WalletTracker/tools "$T/wt/"
cd "$T/wt" && python3 --version && python3 -c "import ssl; print(ssl.OPENSSL_VERSION)"
for t in test_fng_api test_fng_security test_fng_policy test_fng_fuzz; do
  echo "== $t"; env -u WHALE_API_KEY nice -n 19 timeout 300 python3 -B -m unittest "tests.$t" 2>&1 | tail -n 3
done
cd ~ && rm -rf "$T"
```

Ожидаю: у каждого — `OK` (`OK (skipped=…)` можно; у test_fng_fuzz без node
часть договора пропускается — так и напиши). Особенно важны на сервере:
`test_opener_checks_certificates_and_has_no_redirects` и
`test_close_is_the_price_at_midnight_after_the_day` (обе разметки цен).

## Отчёт

1. Выкат: коммит, время запуска службы, счётчики.
2. Журнал: строки `fng:` дословно с временем, счёт за сутки.
3. Вывод разбора копии на диске целиком.
4. Вывод сборки в копии целиком (разметка — первой строкой, если не та).
5. Код ответа без подписи.
6. Версии Python и OpenSSL, итог каждого теста.

Отдельно — что не так; отдельно — что не проверено и почему. Номера чатов,
IP-адреса, ключи не выводить.
