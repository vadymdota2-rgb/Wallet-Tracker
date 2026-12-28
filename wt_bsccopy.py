# © 2026 Wallet Tracker. Все права защищены — см. LICENSE.
"""Копирование спота на BSC — закрытый модуль владельца (сторона API).

Правило владельца 27.12.2026: «Сделай закрытую вкладку, как автоторговля у
нас, чтобы я добавлял кошельки и всё, что нужно, видел».

API ничего не считает и не торгует: передаёт команду вкладки службе
whale-bsccopy (WhaleScanner, tools/bsccopy_live.py) через локальный сокет и
отдаёт её ответ. Ключ кошелька есть только у службы: ни прочитать его, ни
вписать отсюда нельзя. Пределы проверяет сама служба.

Просьба владельца 28.12.2026: «чтобы 2–3 кошелька торговали одновременно», «до 10
кошельков». У каждого своего кошелька — своя служба и свой сокет; n — номер кошелька.
"""
from __future__ import annotations

import json
import os
import re
import socket
from typing import Any

SOCK = os.environ.get("WT_BSCCOPY_SOCK") or "/run/whale-bsccopy/panel.sock"
MAX = 1_000_000      # байт в ответе службы
MOST = 10            # своих кошельков
TIMEOUT = 5.0        # секунд на каждое действие с сокетом
SETS = ("amount_usd", "max_above_pct")


def sock(n: int) -> str:
    d, name = os.path.split(SOCK)
    return SOCK if n == 1 else os.path.join(f"{d}-{n}", name)


def wallets() -> list[int]:
    """Номера своих кошельков: каталог службы остаётся, даже когда она остановлена."""
    return [1] + [n for n in range(2, MOST + 1) if os.path.isdir(os.path.dirname(sock(n)))]


def number(raw: Any) -> int:
    """Номер кошелька из запроса; не назван — первый, чужой — 0."""
    return next((n for n in wallets() if str(raw) == str(n)), 0) if raw is not None else 1


def ask(n: int, *cmd: str) -> dict[str, Any]:
    """Команда службе кошелька n. Ошиблись номером — команда не уходит никому."""
    return {**(call(sock(n), cmd) if n else {"ok": False, "error": "bad"}), "wallets": wallets()}


def call(path: str, cmd: tuple[str, ...]) -> dict[str, Any]:
    """Она не отвечает — так и говорим: значит, и не торгует."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(TIMEOUT)
            c.connect(path)
            c.sendall(json.dumps({"cmd": cmd}).encode() + b"\n")
            b = b""
            while not b.endswith(b"\n") and len(b) <= MAX:
                x = c.recv(65536)
                if not x:
                    break
                b += x
        got = json.loads(b) if len(b) <= MAX else None
    except (OSError, ValueError, RecursionError):
        return {"ok": False, "error": "no_service"}
    if isinstance(got, dict) and got.get("ok") is True:
        return got
    return {"ok": False, "error": "bad" if isinstance(got, dict) else "no_service"}


def status(n: Any = None) -> dict[str, Any]:
    return ask(number(n), "status")


def which(body: Any) -> int:
    return number(body.get("n") if isinstance(body, dict) else None)


def switch(on: bool, body: Any) -> dict[str, Any]:
    return ask(which(body), "start" if on else "stop")


def wallet(op: str, body: Any) -> dict[str, Any]:
    """«Добавить» и «Убрать» кошелёк — только целый адрес BSC."""
    w = body.get("wallet") if isinstance(body, dict) else None
    if not isinstance(w, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", w.strip()):
        return {"ok": False, "error": "bad_wallet", "wallets": wallets()}
    return ask(which(body), op, w.strip().lower())


def setting(body: Any) -> dict[str, Any]:
    """Сумма на монету и предел «выше его цены»; значение проверяет служба."""
    k, v = (body.get("name"), body.get("value")) if isinstance(body, dict) else (None, None)
    if k not in SETS or isinstance(v, bool) or not isinstance(v, (int, float)):
        return {"ok": False, "error": "bad", "wallets": wallets()}
    return ask(which(body), "set", str(k), repr(v))
