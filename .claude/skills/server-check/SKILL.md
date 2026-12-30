---
name: server-check
description: Проверка Wallet-Tracker на боевом сервере — только чтение: выкат дошёл ли (автовыкат), служба whale-api и nginx, карта ликвидаций по docs/check-liqmap-server.md, перекосы фандинга по docs/check-fund-server.md, страх и жадность по docs/check-fng-server.md, доминация и альтсезон по docs/check-dom-server.md, ETF по docs/check-etf-server.md, календарь по docs/check-calendar-server.md, макро-глобус по docs/check-macro-server.md, журнал API; разбор отчёта сервера в сессии разработки. Автоторговля — по docs/check-autotrade-server.md в WhaleScanner. Использовать, когда владелец просит «проверь на сервере» или присылает отчёт сервера.
---

# Проверка на сервере — только чтение

Сервер — `~/WalletTracker` (приложение и API) и `~/WhaleScanner` (бот и
автоторговля). На нём ключи и данные людей.

## Документы проверки

| Что | Документ |
|---|---|
| Карта ликвидаций | `docs/check-liqmap-server.md` (здесь) |
| Перекосы фандинга (доски, поиск, значки, тесты модуля) | `docs/check-fund-server.md` (здесь) |
| Страх и жадность (разметка цен, копия ответа, закрытия по дням, тесты модуля) | `docs/check-fng-server.md` (здесь) |
| Доминация и альтсезон (пересчёт индекса по копии свечей, доли CoinMarketCap и длина их истории, тесты) | `docs/check-dom-server.md` (здесь) |
| Институциональные потоки (ETF): копии ответа и отчётов SEC, сверка с набором TFTC, подпись SoSoValue, тесты | `docs/check-etf-server.md` (здесь) |
| Календарь событий (бесплатный): расписания ведомств на диске, источники сейчас, ответ без подписи, тесты | `docs/check-calendar-server.md` (здесь) |
| Макро-глобус (бесплатный): ряды ОЭСР, Евростата и Всемирного банка на диске, источники сейчас, ответ без подписи (индекс, источники), тесты | `docs/check-macro-server.md` (здесь) |
| Автоторговля (служба, вкладка, ключи, Bitget) | `docs/check-autotrade-server.md` в WhaleScanner и его навык `server-check` |
| Сканер биткоина (потоки и крупные ордера BTC) | `docs/check-btc-server.md` в WhaleScanner |
| Выкат, служба API, nginx | раздел ниже |

## Выкат, API, nginx

```bash
git -C ~/WalletTracker log --oneline -1; git -C ~/WhaleScanner log --oneline -1
systemctl is-active whale-api nginx wt-autodeploy.timer
systemctl show whale-api -p ActiveEnterTimestamp -p MemoryCurrent -p NRestarts
journalctl -u wt-autodeploy --since -1h --no-pager | tail -n 30     # что выкатилось и откатилось
journalctl -u whale-api --since -1h --no-pager | grep -E 'Traceback|Error|error' | tail -n 30
```

Версия старее последнего коммита — ничего не тянуть руками: доложить и
ждать автовыкат (он же откатывает сломанное — тогда в его журнале строка отката).

## Запрещено

- `sudo`, правка файлов, перезапуск служб, `git pull`/`checkout`/`reset`,
  `nginx -s`, установка пакетов.
- Открывать или печатать `/etc/whale-api.env`, `/etc/whale-autotrade.env`,
  значения переменных окружения служб, токены, ключи, подписи.
- Писать в боевые базы: SQLite только `mode=ro` (`sqlite3 "file:<путь>?mode=ro"`).
- Python — с `-B`, скрипты и копии модулей — только в `T=$(mktemp -d)`, в
  конце `rm -rf "$T"`. Тяжёлое — `nice -n 19`.

## Отчёт

- Номера чатов, IP-адреса и кошельки людей не выводить; кошелёк — первые 10 знаков.
- Строки журнала — дословно, с временем.
- Что не так — отдельным списком; что не проверено и почему — тоже.

## В сессии разработки

Доступа к серверу нет: проверку делает Claude на сервере по документу.
Поменялось поведение, видимое на сервере, — поправь документ проверки в том
же коммите. Отчёт сервера: сначала — дошёл ли выкат, потом каждую строку
«что не так» найти в коде и объяснить владельцу; ошибку кода — исправить по
навыку `module-release`.
