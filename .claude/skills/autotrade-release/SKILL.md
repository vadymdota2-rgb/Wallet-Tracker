---
name: autotrade-release
description: Выпуск изменений автоторговли в Wallet-Tracker (вкладка «Автоторговля» src/screens/AutotradeScreen.tsx и autotradeUi.tsx, src/lib/autotrade.ts, types.ts, api.ts, сервер wt_autotrade.py, wt_hl_budget.py, wt_okx_budget.py, маршруты /api/owner/autotrade в whale_api.py, их тесты и tools/mutate-autotrade.py) — все проверки как в CI, сборка html/, коммит и пуш в ветку и main (автодеплой). Использовать перед каждым коммитом, который трогает автоторговлю, и когда CI автоторговли красный.
---

# Выпуск автоторговли — Wallet-Tracker

Здесь закрытая вкладка владельца и API модуля; сама торговля — служба в
репозитории WhaleScanner (у него свой навык `autotrade-release`). Изменение,
задевшее оба репозитория, проходит оба навыка. Пуш в `main` — автодеплой:
непроверенная вкладка сразу у владельца в Telegram.

## Правила, которые не нарушать

- Вкладка и маршруты `/api/owner/autotrade…` — только для владельца.
- Ключи бирж и токены (OKX, Bitget, `API_KEY`, `CMC_API_KEY`, `BOT_TOKEN`) —
  никогда в репозитории, в выводе, в тестах. Ключи друзей вводит владелец,
  служба хранит их только зашифрованными, не пишет в журнал и не отдаёт назад.
- Чтобы проверить мутанта, **не править код**: подмена внутри процесса теста
  допустима. Весь `tools/mutate-autotrade.py` локально **не запускать** — это CI.
- Тестовый файл Python запускается и как скрипт: `unittest.main()` — последним.
- Код вкладки не содержит сетевых слов (`WebSocket`, `fetch(`, `XMLHttpRequest`… — правило
  `tests/test_autotrade_policy.py`), даже в тексте для человека: пишем «сокет».
- `html/` — собранная вкладка, она в репозитории: после правки `src/` пересобрать
  и закоммитить вместе с кодом (старые `html/assets/index-*.js` удаляются сборкой).
- История не переписывается; пулл-реквесты не создавать; модель ассистента не упоминать.

## 1. Каждое правило владельца — в коде, тесте и мутанте

Комментарий с датой правила (`правило владельца ДД.ММ.ГГГГ: «…»`), тест,
который падает без правила, мутант в `tools/mutate-autotrade.py` (списки `TS`,
`PY`, `HB`, `OKB`, `API`). Видимое владельцу — e2e-тест в
`tests/e2e/autotrade.e2e.test.ts` с точным текстом вкладки.

## 2. Проверки — все

Из корня `Wallet-Tracker` (зависимости: `npm ci`, если `node_modules` нет):

```bash
export PYTHONDONTWRITEBYTECODE=1
export COVERAGE_FILE="$(mktemp -d)/.coverage"   # данные покрытия — не в репозиторий
python3 -m py_compile whale_api.py wt_autotrade.py wt_hl_budget.py wt_okx_budget.py

# Строгие типы Python
uv tool run mypy==1.11.2 --strict --python-version 3.11 wt_autotrade.py wt_hl_budget.py wt_okx_budget.py

# Анализатор Python (как в CI)
uv tool run ruff@0.15.8 check --target-version py310 \
  --select E,F,W,B,UP,SIM,PL,RUF,S,BLE,I --ignore E501,PLR2004,RUF001,RUF002,RUF003,S310,S603,S607 \
  wt_autotrade.py tests/test_autotrade.py tests/test_autotrade_contract.py tools/mutate-autotrade.py \
  wt_hl_budget.py tests/test_hl_budget.py wt_okx_budget.py tests/test_okx_budget.py tests/test_autotrade_policy.py

# Покрытие сервера автоторговли — 100 % строк и ветвлений
uv tool run --python 3.12 --from coverage==7.6.1 coverage run --branch \
  --include='*/wt_autotrade.py,*/wt_hl_budget.py,*/wt_okx_budget.py' \
  -m unittest tests.test_autotrade tests.test_autotrade_contract tests.test_hl_budget tests.test_okx_budget
uv tool run --python 3.12 --from coverage==7.6.1 coverage report -m --fail-under=100

# Типы TypeScript, тесты расчёта и сервера
npm run -s typecheck && npm run -s typecheck:tests && npm run -s typecheck:autotrade
npm test; echo "npm test: код $?"   # 0 — да; внутри и JS-тесты, и ВСЕ Python-тесты сервера (их провал — не «# fail»)

# Сборка вкладки и проверка в браузере (230+ тестов, ~4 минуты — в фоне)
npm run -s build
T=$(mktemp -d); npm run -s test:e2e > "$T/e2e.log" 2>&1
grep -E '^# (tests|pass|fail)' "$T/e2e.log"; grep -E '^\s*not ok' "$T/e2e.log"   # ждём fail 0 и ни одного not ok

# Списки мутантов: каждый текст — ровно один раз, имена без повторов
python3 -B .claude/skills/autotrade-release/scripts/check_mutants.py .   # ждём «bad 0 … dup []»
```

e2e: Playwright проекта — 1.56.1. Если его Chromium не установлен, поставить
браузер во временный каталог: `PLAYWRIGHT_BROWSERS_PATH=<временный каталог> npx playwright install chromium`
и запускать e2e с тем же `PLAYWRIGHT_BROWSERS_PATH`. Упавший e2e смотреть по
полному логу (`not ok`, `error:`), а не по хвосту вывода.

## 3. Коммит и пуш

```bash
git add <свои файлы> html        # html/ — вместе с src/
git commit -m "Автоторговля: <что сделано>

<почему: правило владельца и дата>

Co-Authored-By: <как требует сессия>"
for i in 1 2 3 4; do git push -q -u origin <рабочая ветка> && git push -q origin HEAD:main && break; sleep $((2**i)); done
```

## 4. После пуша — CI до зелёного

`gh api repos/vadymdota2-rgb/Wallet-Tracker/commits/<sha>/check-runs`; лог задания —
`gh api repos/vadymdota2-rgb/Wallet-Tracker/actions/jobs/<id>/logs`. Ждать в фоне.
Выживший мутант — слабый тест: усилить тест, мутанта не удалять. Отчитаться
владельцу, когда всё зелёное или что именно красное и почему.
