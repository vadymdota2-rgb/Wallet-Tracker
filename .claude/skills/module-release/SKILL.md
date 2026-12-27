---
name: module-release
description: Выпуск любой правки Wallet-Tracker, кроме автоторговли — экраны и разделы приложения (src/), API (whale_api.py, wt_*.py), модули с своими проверками (халвинг, ETF, альтсезон/доминация, страх и жадность, карта ликвидаций, рынки, скринер), nginx и автовыкат. Все проверки как в CI, сборка html/, сторож tools/guard.py, коммит и пуш в ветку и main. Использовать перед каждым коммитом в Wallet-Tracker и когда CI красный.
---

# Выпуск Wallet-Tracker (приложение и API)

Автоторговля — свой навык `autotrade-release`. Оплата Премиума — ещё и навык
`premium-payments` (WhaleScanner).

## 1. Какие проверки у модуля

Все шаги CI — `.github/workflows/tests.yml`. Модуль упоминается там в
анализаторе ruff (группа файлов), в своём `typecheck:<модуль>`, в мутациях
`tools/mutate-<модуль>.py` и e2e `tests/e2e/<модуль>.e2e.test.ts`:

| Модуль | Сервер | Приложение | Строгий TS | Мутации (CI) | e2e |
|---|---|---|---|---|---|
| Халвинг | `wt_halving.py` | `src/lib/halving.ts` | `typecheck:halving` | `mutate-halving` | `halving` |
| Институциональные потоки (ETF) | `wt_etf.py` | `src/lib/etf.ts`, `EtfScreen` | `typecheck:etf` | `mutate-etf` | `etf` |
| Альтсезон / доминация | `wt_dom.py` | `src/lib/dom.ts`, `DominanceScreen` | `typecheck:dom` | — | `dom` |
| Страх и жадность | `wt_fng.py` | `src/lib/fng.ts`, `FearGreedScreen` | `typecheck:fng` | `mutate-fng` | `fng` |
| Карта ликвидаций | `wt_liqmap.py` | `src/lib/liqmap.ts`, `LiqMapScreen` | `typecheck:liqmap` | `mutate-liqmap` | `liqmap` |
| Рынки | `wt_markets.py` | `src/lib/markets.ts` | `typecheck:markets` | `mutate-markets` | `markets` |
| Скринер и Фибо | `wt_screen.py` | `src/lib/screener.ts`, `fibo.ts` | `typecheck:screen` | `mutate-screen` | `screener` |
| Копирование BSC (только владелец) | `wt_bsccopy.py` | `src/lib/bsccopy.ts`, `BscCopyScreen` | `typecheck:bsccopy` | `mutate-bsccopy` | `bsccopy` |
| Прочее (кошельки, дайджест, щит, казначейства, капитализация, биткоин) | `whale_api.py`, `wt_*.py` | `src/` | общий `typecheck` | — | `wallet`, `hints` |

Список — на момент записи; верить CI-файлу, если они расходятся. Строгий TS
модуля (`tools/typecheck-<модуль>.mjs`) перечисляет его файлы: новый файл
модуля — дописать туда.

## 2. Проверки — все

Из корня `Wallet-Tracker` (`npm ci`, если нет `node_modules`):

```bash
export PYTHONDONTWRITEBYTECODE=1
# Сервер: синтаксис без устаревших конструкций, все тесты сервера
python3 -W error::SyntaxWarning -W error::DeprecationWarning -m compileall -q -x '(node_modules|html|\.git)/' .
python3 -m unittest discover -s tests -p 'test_*.py'

# Строгие типы Python (все модули сервера со строгими типами)
uv tool run mypy==1.11.2 --strict --python-version 3.11 wt_autotrade.py wt_hl_budget.py wt_okx_budget.py wt_halving.py \
  wt_etf.py wt_treasury.py wt_dom.py wt_mcap.py wt_btc.py wt_fng.py wt_liqmap.py wt_markets.py wt_screen.py

# Анализатор: та группа файлов, где твой модуль, — команда целиком из CI
# (шаги «Анализатор Python …»), запускать как `uv tool run ruff@0.15.8 check …`

# Приложение: типы (общие, тесты и строгие модульные), тесты расчёта и сервера
npm run -s typecheck && npm run -s typecheck:tests
for m in halving etf dom fng liqmap markets screen autotrade; do npm run -s typecheck:$m || echo "ПРОВАЛ: $m"; done
npm test; echo "npm test: код $?"   # 0 — да; внутри и JS-тесты, и ВСЕ Python-тесты сервера (их провал — не «# fail»)

# Сборка и браузер (≈4 минуты — в фоне)
npm run -s build
T=$(mktemp -d); npm run -s test:e2e > "$T/e2e.log" 2>&1
grep -E '^# (tests|pass|fail)' "$T/e2e.log"; grep -E '^\s*not ok' "$T/e2e.log"   # fail 0, ни одного not ok

# Сторож проекта: приложение и бот вместе (в CI его нет — бота там нет)
python3 -B tools/guard.py ../WhaleScanner
```

- Тексты менялись — сначала `python3 tools/sync-i18n.py` (навык `i18n-texts`).
- Перевод USD₮ (`src/lib/ton.ts`) менялся — `node tools/ton-boc-check.mjs`.
- `tools/guard.py`: строки `BAD` про **возраст данных** (снимки разлоков,
  рейтинг монет — «не старше N дней») — не ошибка кода: данные обновляет
  скрипт на сервере (`tools/sync-*.py --write`), это владельцу. Строка `BAD`
  про код — сравнить с тем, что было до правки: свою — чинить; старую — сказать владельцу.
- e2e падает — смотреть полный лог (`not ok`, `error:`), не хвост вывода.
  Playwright проекта — 1.56.1; нет его Chromium — `PLAYWRIGHT_BROWSERS_PATH=<временный каталог> npx playwright install chromium`.
- Мутации модуля целиком — только CI; новый мутант добавить в
  `tools/mutate-<модуль>.py`, проверить его подменой в процессе теста.

## 3. Коммит и пуш

```bash
git add <свои файлы> html        # html/ — вместе с src/
git commit -m "<Раздел>: <что сделано>

<почему: правило владельца и дата>

<подпись, как требует сессия>"
for i in 1 2 3 4; do git push -q -u origin <рабочая ветка> && git push -q origin HEAD:main && break; sleep $((2**i)); done
```

После пуша — CI на коммите в `main`:
`gh api repos/vadymdota2-rgb/Wallet-Tracker/commits/<sha>/check-runs`, логи —
`…/actions/jobs/<id>/logs`. Ждать в фоне; красное — чинить причину, выживший
мутант — усилить тест. Владельцу — итог: что вышло и что проверено.
