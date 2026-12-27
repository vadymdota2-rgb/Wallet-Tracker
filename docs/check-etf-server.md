# Проверка «Институциональных потоков» (ETF) на сервере

Для Claude на сервере. Только смотри и докладывай: ничего не меняй, не
перезапускай, не правь файлы и настройки, без `sudo`, без `git pull`.
`/etc/whale-api.env` и переменные окружения службы не открывай и не выводи
(там и `WT_SEC_UA` — подпись для SEC с почтой владельца: её не печатать).
Python — только с `-B`, копии и скрипты — только во временном каталоге
`T=$(mktemp -d)`, в конце `rm -rf "$T"`. Наружу — только один запрос к
набору TFTC (тот же, что модуль делает раз в час); SEC и CFTC не
спрашиваются — по ним смотрим копии на диске.

Модули: `wt_etf.py` (`/api/etf`, только Премиум) — потоки спотовых
биткоин-ETF США (набор TFTC; цифры — SoSoValue), запас фондов (отчёты SEC
плюс потоки после них), позиции на CME (CFTC); `wt_treasury.py` — отчёты
фондов и компаний в SEC. Устройство — README, раздел «Институциональные
потоки (ETF)».

## 1. Выкат

```bash
cd ~/WalletTracker && git log --oneline -1 && systemctl is-active whale-api nginx wt-autodeploy.timer
git log -1 --format='последний коммит *.py: %h %ci %s' -- ':(top,glob)*.py'
systemctl show whale-api -p ActiveEnterTimestamp -p NRestarts
grep -c '           "(CC BY 4.0: creativecommons.org/licenses/by/4.0/). Data provided by SoSoValue")' wt_etf.py
grep -c '        _log(f"SEC: HTTP {e.code}")' wt_treasury.py
grep -c '                    _log(f"SEC: не уложился в {timeout:.0f} с")' wt_treasury.py
grep -c '    return f"{when} · TFTC · SoSoValue"' wt_digest_img.py
grep -c 'TFTC = "https://www.tftc.io/bitcoin-etf-flows/data.json"' wt_etf.py
grep -c '    etf.set_cache_file(os.path.join(CACHE_DIR, "etf.json"))' whale_api.py
grep -c 'href={SOSO_URL}' src/screens/EtfScreen.tsx
grep -l 'Data provided by' html/assets/*.js | wc -l | awk '{print ($1 > 0)}'
```

Ожидаю: коммит «ETF, жёсткая ревизия…» или новее; службы active;
whale-api запущена ПОСЛЕ последнего коммита, менявшего `*.py` в корне; все
восемь счётчиков — 1 (последний — подпись SoSoValue уже в собранном
приложении). Выкат не пришёл — так и напиши и остальное не делай.

## 2. Журнал службы

```bash
journalctl -u whale-api --since -48h --no-pager | grep -E ' (etf|treasury): ' | tail -n 40
journalctl -u whale-api --since -48h --no-pager | grep -E ' (etf|treasury): ' | sed -E 's/.*(etf|treasury): ([^:0-9]+).*/\1: \2/' | sort | uniq -c | sort -rn | head
journalctl -u whale-api --since -48h --no-pager | grep -E 'Traceback' -A3 | grep -B1 -A2 -E 'wt_etf|wt_treasury' | tail -n 20
```

Ожидаю: строк мало. Допустимо изредка: `etf: www.tftc.io: …` или
`publicreporting.cftc.gov: …` (сбой источника — часть берётся из прошлой
сборки), `treasury: SEC: HTTP 429` или `SEC: не уложился …` единично.
Тревога, если:
- `treasury: SEC не ответил` каждые 12 ч подряд, или `SEC: HTTP 403`
  (подпись `WT_SEC_UA` не принята или её нет — значение не открывай, просто
  напиши);
- `etf: запас: свой … BTC, по сводке … BTC` (своя оценка и сводка TFTC
  разошлись больше чем на 10 %);
- `etf: новый фонд в наборе TFTC: …` (фонда нет в списке — нужен в
  `wt_treasury.ETFS`);
- `etf: набор TFTC: фондов больше …`, `копия на диске: …`, `сборка: …`,
  `фон не запущен`;
- Traceback со словом wt_etf или wt_treasury.

Строки — дословно, с временем. Если в строке вдруг видна почта (`@`) — не
выводи её, напиши «в журнале почта».

## 3. Копии на диске: то, что видят люди

```bash
F=$(find ~ /var/lib /srv /opt -name etf.json -path '*cache*' 2>/dev/null | head -n 1); D=$(dirname "${F:-/nonexistent}")
echo "папка кэша: ${F:+$D}"; ls -l "$D"/etf.json "$D"/sec_funds.json "$D"/sec_companies.json 2>&1 | sed "s|$D/||"
ls "$D" 2>/dev/null | grep -E '^(etf|sec_).*\.tmp$' | head
[ -n "$F" ] && python3 -B - "$D" <<'PY'
import json, sys, time
D = sys.argv[1]
day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
got = json.load(open(f"{D}/etf.json")); r = got["v"]
b = r["coins"]["btc"]
print("собран", round((time.time() - got["at"]) / 60), "мин назад; ok", r["ok"], "| подпись:", r["by"])
print("данные по", b["through"], "| последний день", day(b["days"][-1][0]), "| дней", len(b["days"]), "| цена", b["px"])
last = b["days"][-1]
print("последний день: итог $", last[1] * 1000, "монет", last[2], "| сумма фондов $", sum(v or 0 for v in last[4]) * 1000)
hold = sum(f["hold"] for f in b["funds"])
tna = b["tna"][-1] if b.get("tna") else None
print("фондов", len(b["funds"]), "| запас по фондам", round(hold), "BTC | сводка TFTC:", round(tna[1] / b["days"][-1][3]) if tna else "нет",
      "на", day(tna[0]) if tna else "")
for f in b["funds"][:4]:
    print(" ", f["t"], f["n"], "запас", f["hold"], "комиссия", f["fee"], "с запуска $", f["cum"])
print("держатели:", [(h[3], h[4], day(h[5]) if h[5] else "сегодня") for h in r["holders"][:6]])
cme = (r.get("cme") or {}).get("btc") or []
print("CME: недель", len(cme), "последняя", day(cme[-1][0]) if cme else None, "открытый интерес", cme[-1][1] if cme else None)
for name in ("sec_funds.json", "sec_companies.json"):
    try:
        s = json.load(open(f"{D}/{name}")); print(name, "собран", round((time.time() - s["at"]) / 3600, 1), "ч назад; записей", len(s["v"]))
    except OSError:
        print(name, "нет")
PY
```

Ожидаю: `etf.json` моложе 1–2 часов, `ok True`, подпись начинается с «The
Commoner Bitcoin ETF Tracker by TFTC» и кончается «Data provided by
SoSoValue»; «данные по» — последний торговый день США (в выходные и
праздники — пятница или раньше, не старше 5 суток); итог дня = сумме
фондов; запас по фондам и по сводке TFTC — в пределах 1–2 % друг от друга
(больше 10 % — тревога, см. шаг 2); фондов — 13; у IBIT, FBTC, GBTC — имя,
комиссия и запас (у IBIT — сотни тысяч BTC). CME: последняя неделя — не
старше 10 суток (отчёт за вторник выходит в пятницу). `sec_funds.json` и
`sec_companies.json` — моложе 12–14 ч (старше суток — SEC не отвечает,
см. шаг 2); `*.tmp` нет.

## 4. Набор TFTC сейчас против того, что видят люди (один запрос)

```bash
T=$(mktemp -d) && cp ~/WalletTracker/wt_etf.py ~/WalletTracker/wt_treasury.py "$T/" && cd "$T" && timeout 120 python3 -B - "$D" <<'PY'
import json, sys, time
import wt_etf as e
day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
raw = e._get(e.TFTC, 30) or {}
print("набор: данные по", raw.get("updatedThrough"), "| attribution:", raw.get("attribution"))
print("licenseNote:", (raw.get("licenseNote") or "")[:300])
t = e._tftc()
served = json.load(open(f"{sys.argv[1]}/etf.json"))["v"]["coins"]["btc"]
by_day = {d[0]: d for d in served["days"]}
diff = [(day(ts), round(tot / 1000), by_day[ts][1]) for ts, (_, tot) in t.days.items() if ts in by_day and round(tot / 1000) != by_day[ts][1]]
print("дней в наборе", len(t.days), "| у людей", len(served["days"]), "| итоги дня расходятся:", len(diff), diff[-5:])
PY
cd ~ && rm -rf "$T"
```

Ожидаю: «данные по» — как в шаге 3 или на день новее (набор обновился, а
ответ ещё нет — до часа); `attribution` — «The Commoner Bitcoin ETF Tracker
by TFTC…»; в `licenseNote` — про SoSoValue (если текст условий изменился —
приведи его целиком: может понадобиться новая подпись). Расходятся — 0 или
последние 1–2 дня (TFTC уточняет последний день утром); больше — тревога,
приложи список.

## 5. Закрыто ли без Премиума

```bash
curl -s -o /dev/null -w "etf без подписи: %{http_code}\n" "https://wallettracker.pl/api/etf"
```

Ожидаю: не 200 (401 или 403).

## 6. Тесты модулей на сервере (Python и OpenSSL как в бою)

Без сети, без настоящих баз и ключей — всё подменено в тестах.

```bash
T=$(mktemp -d) && mkdir -p "$T/wt"
cp ~/WalletTracker/*.py "$T/wt/" && cp -r ~/WalletTracker/tests ~/WalletTracker/src ~/WalletTracker/tools ~/WalletTracker/fonts "$T/wt/" 2>/dev/null
cd "$T/wt" && python3 --version && python3 -c "import ssl; print(ssl.OPENSSL_VERSION)"
for t in test_etf_api test_etf_fuzz test_etf_security test_etf_policy test_treasury test_treasury_security test_disk_cache test_etf_day_alert test_digest_sources; do
  echo "== $t"; env -u WT_SEC_UA -u WHALE_API_KEY nice -n 19 timeout 600 python3 -B -m unittest "tests.$t" 2>&1 | tail -n 3
done
cd ~ && rm -rf "$T"
```

Ожидаю: у каждого — `OK` (`OK (skipped=…)` можно: без Pillow часть
дайджеста пропускается — так и напиши). Особенно важны на сервере:
`test_tls_minimum_does_not_depend_on_the_system` (у обоих модулей) и
`test_failure_reason_is_logged_without_the_contact`.

## Отчёт

1. Выкат: коммит, время запуска службы, счётчики.
2. Журнал: строки `etf:` и `treasury:` дословно с временем (без почты), счёт за двое суток.
3. Вывод разбора копий целиком.
4. Вывод сверки с набором TFTC целиком (licenseNote — если изменился).
5. Код ответа без подписи.
6. Версии Python и OpenSSL, итог каждого теста.

Отдельно — что не так; отдельно — что не проверено и почему. Номера чатов,
IP-адреса, ключи и почту не выводить.
