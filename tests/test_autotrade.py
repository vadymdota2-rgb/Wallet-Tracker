"""Копирование трейдеров — закрытый модуль владельца (wt_autotrade, маршруты API).

Вкладка и её данные — только владельцу: чужому (даже с верной подписью) —
тот же 404, что у несуществующего адреса, и строка «[AUTO] чужой запрос» в
журнал; поле owner в /api/me — только у владельца. Бэктеста нет (удалён
06.12.2026): ни маршрута «Пересчитать», ни итога в ответе.
"""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import whale_api as api  # noqa: E402 — после sys.path
import wt_autotrade as at  # noqa: E402

OWNER = "546348566"
STATUS = {"ok": True, "on": True, "live": None}


def request(method: str, path: str, chat: str, payload: bytes = b"{}") -> tuple[int, dict, str]:
    """Запрос целиком через Handler, без сокета: код, тело, журнал."""
    h = api.Handler.__new__(api.Handler)
    body = payload if method == "POST" else b""
    req = (f"{method} {path} HTTP/1.1\r\nHost: x\r\nX-Api-Key: k\r\nX-Telegram-Init-Data: sig\r\n"
           f"Content-Length: {len(body)}\r\n\r\n").encode() + body
    h.rfile, h.wfile = io.BytesIO(req), io.BytesIO()
    h.client_address, h.request, h.close_connection = ("127.0.0.1", 1), None, True
    h.server = mock.Mock()
    out = io.StringIO()
    with mock.patch.object(api, "API_KEY", "k"), mock.patch.object(api, "OWNER_CHAT_ID", OWNER), \
            mock.patch.object(api.Handler, "_user", lambda _self, _qs: chat), \
            mock.patch.object(api.autotrade, "status", return_value=STATUS), \
            mock.patch.object(api.autotrade, "start_cmd", return_value={"ok": True, "on": True}) as on, \
            mock.patch.object(api.autotrade, "stop_cmd", return_value={"ok": True, "on": False}) as off, \
            mock.patch.object(api.sys, "stderr", io.StringIO()), mock.patch("sys.stdout", out):
        h.handle_one_request()
    head, _, raw = h.wfile.getvalue().partition(b"\r\n\r\n")
    request.switched = (on.call_count, off.call_count)  # type: ignore[attr-defined]
    return int(head.split()[1]), json.loads(raw), out.getvalue()


class OwnerOnlyTest(unittest.TestCase):
    def test_owner_sees_stats(self):
        code, body, _ = request("GET", "/api/owner/autotrade", OWNER)
        self.assertEqual((code, body), (200, STATUS))
        code, body, _ = request("POST", "/api/owner/autotrade/run", OWNER)
        self.assertEqual((code, body), (404, {"ok": False, "error": "not_found"}), "«Пересчитать» больше нет")

    def test_stranger_gets_plain_404_and_a_log_line(self):
        for chat in ("123", "5463485660", " " + OWNER):
            code, body, log = request("GET", "/api/owner/autotrade", chat)
            self.assertEqual((code, body), (404, {"ok": False, "error": "not_found"}))
            self.assertIn("[AUTO] чужой запрос /api/owner/autotrade", log)
        # Без подписи — тоже 404 (как неизвестный адрес), без строки: подписи нет — некого записать.
        code, body, log = request("GET", "/api/owner/autotrade", "")
        self.assertEqual((code, body), (404, {"ok": False, "error": "not_found"}))
        self.assertEqual(log, "")
        # Ответ чужому неотличим от несуществующего адреса.
        self.assertEqual(request("GET", "/api/owner/nothing", "123")[:2], (404, {"ok": False, "error": "not_found"}))

    def test_start_stop_only_for_owner(self):
        for path in ("/api/owner/autotrade/start", "/api/owner/autotrade/stop"):
            code, body, log = request("POST", path, "123")
            self.assertEqual((code, body, request.switched), (404, {"ok": False, "error": "not_found"}, (0, 0)))  # type: ignore[attr-defined]
            self.assertIn("[AUTO] чужой запрос", log)
        code, body, _ = request("POST", "/api/owner/autotrade/start", OWNER)
        self.assertEqual((code, body["on"], request.switched), (200, True, (1, 0)))  # type: ignore[attr-defined]
        code, body, _ = request("POST", "/api/owner/autotrade/stop", OWNER)
        self.assertEqual((code, body["on"], request.switched), (200, False, (0, 1)))  # type: ignore[attr-defined]

    def test_bitget_start_stop_only_for_owner(self):
        """Свой счёт Bitget (14.12.2026): «Старт»/«Стоп» — только владельцу (чужим — 404 без вызова)."""
        for op in ("start", "stop"):
            with mock.patch.object(api.autotrade, "bitget_cmd", return_value={"ok": True, "on": op == "start"}) as call:
                code, body, log = request("POST", f"/api/owner/autotrade/bitget/{op}", "123")
                self.assertEqual((code, body, call.call_count), (404, {"ok": False, "error": "not_found"}, 0))
                self.assertIn("[AUTO] чужой запрос", log)
                code, body, _log = request("POST", f"/api/owner/autotrade/bitget/{op}", OWNER)
                self.assertEqual((code, body, call.call_args.args), (200, {"ok": True, "on": op == "start"}, (op == "start",)))

    def test_friend_accounts_only_for_owner_and_key_never_logged(self):
        """Счета друзей — только владельцу (чужим — 404 без вызова); ключ из
        тела — в функцию модуля, но не в журнал и не в ответ."""
        key = {"name": "Саша", "key": "AK-very-secret", "secret": "SK-very-secret", "passphrase": "PP-very-secret"}
        for op in ("add", "key", "start", "stop", "remove", "start_all", "stop_all"):
            fn = {"add": "account_add", "key": "account_key", "remove": "account_remove",
                  "start_all": "account_switch_all", "stop_all": "account_switch_all"}.get(op, "account_switch")
            with mock.patch.object(api.autotrade, fn, return_value={"ok": True, "accounts": []}) as call:
                code, body, log = request("POST", f"/api/owner/autotrade/accounts/{op}", "123", json.dumps(key).encode())
                self.assertEqual((code, body, call.call_count), (404, {"ok": False, "error": "not_found"}, 0), op)
                code, body, log = request("POST", f"/api/owner/autotrade/accounts/{op}", OWNER, json.dumps(key).encode())
                self.assertEqual((code, body, call.call_count), (200, {"ok": True, "accounts": []}, 1), op)
                if op.endswith("_all"):
                    self.assertEqual(call.call_args.args, (op == "start_all",), op)
                else:
                    self.assertEqual(call.call_args.args[0], key, op)
                if op in ("start", "stop"):
                    self.assertEqual(call.call_args.args[1], op == "start")
            self.assertNotIn("very-secret", log)

    def test_friend_detail_only_for_owner(self):
        """Разворот друга — только владельцу (чужим — 404 без вызова); id — из адреса."""
        with mock.patch.object(api.autotrade, "account_detail", return_value={"ok": True, "id": "0a1b2c3d"}) as call:
            code, body, _log = request("GET", "/api/owner/autotrade/account?id=0a1b2c3d", "123")
            self.assertEqual((code, body, call.call_count), (404, {"ok": False, "error": "not_found"}, 0))
            code, body, _log = request("GET", "/api/owner/autotrade/account?id=0a1b2c3d", OWNER)
            self.assertEqual((code, body, call.call_args.args), (200, {"ok": True, "id": "0a1b2c3d"}, ("0a1b2c3d",)))
            request("GET", "/api/owner/autotrade/account", OWNER)
            self.assertEqual(call.call_args.args, ("",), "без id — пустой (модуль ответит not_found)")

    def test_trader_detail_only_for_owner(self):
        """Разворот трейдера — только владельцу (чужим — 404 без вызова); кошелёк — из адреса."""
        w = "0x" + "b" * 40
        with mock.patch.object(api.autotrade, "trader_detail", return_value={"ok": True, "wallet": w}) as call:
            code, body, _log = request("GET", f"/api/owner/autotrade/trader?wallet={w}", "123")
            self.assertEqual((code, body, call.call_count), (404, {"ok": False, "error": "not_found"}, 0))
            code, body, _log = request("GET", f"/api/owner/autotrade/trader?wallet={w}", OWNER)
            self.assertEqual((code, body, call.call_args.args), (200, {"ok": True, "wallet": w}, (w,)))
            request("GET", "/api/owner/autotrade/trader", OWNER)
            self.assertEqual(call.call_args.args, ("",), "без кошелька — пустой (модуль ответит not_found)")

    def test_kept_add_only_for_owner(self):
        """Сохранить трейдера — только владельцу (чужим — 404 без вызова)."""
        w = {"wallet": "0x" + "a" * 40}
        with mock.patch.object(api.autotrade, "kept_add", return_value={"ok": True}) as call:
            code, body, _log = request("POST", "/api/owner/autotrade/kept/add", "123", json.dumps(w).encode())
            self.assertEqual((code, body, call.call_count), (404, {"ok": False, "error": "not_found"}, 0))
            code, body, _log = request("POST", "/api/owner/autotrade/kept/add", OWNER, json.dumps(w).encode())
            self.assertEqual((code, body, call.call_count, call.call_args.args[0]), (200, {"ok": True}, 1, w))

    def test_kept_remove_only_for_owner(self):
        """Удалить сохранённого трейдера — только владельцу (чужим — 404 без вызова)."""
        w = {"wallet": "0x" + "a" * 40}
        with mock.patch.object(api.autotrade, "kept_remove", return_value={"ok": True}) as call:
            code, body, _log = request("POST", "/api/owner/autotrade/kept/remove", "123", json.dumps(w).encode())
            self.assertEqual((code, body, call.call_count), (404, {"ok": False, "error": "not_found"}, 0))
            code, body, _log = request("POST", "/api/owner/autotrade/kept/remove", OWNER, json.dumps(w).encode())
            self.assertEqual((code, body, call.call_count, call.call_args.args[0]), (200, {"ok": True}, 1, w))

    def test_kept_ban_only_for_owner(self):
        """Бан кандидата и снятие бана — только владельцу (чужим — 404 без вызова)."""
        w = {"wallet": "0x" + "a" * 40}
        for name in ("ban", "unban"):
            with mock.patch.object(api.autotrade, f"kept_{name}", return_value={"ok": True}) as call:
                code, body, _log = request("POST", f"/api/owner/autotrade/kept/{name}", "123", json.dumps(w).encode())
                self.assertEqual((code, body, call.call_count), (404, {"ok": False, "error": "not_found"}, 0))
                code, body, _log = request("POST", f"/api/owner/autotrade/kept/{name}", OWNER, json.dumps(w).encode())
                self.assertEqual((code, body, call.call_count, call.call_args.args[0]), (200, {"ok": True}, 1, w))

    def test_owner_flag_only_for_owner(self):
        with mock.patch.object(api, "OWNER_CHAT_ID", OWNER):
            self.assertTrue(api.is_owner(OWNER))
            for chat in ("", "1", OWNER + "0"):
                self.assertFalse(api.is_owner(chat))
        with mock.patch.object(api, "OWNER_CHAT_ID", ""):
            self.assertFalse(api.is_owner(""))


class ModuleFilesTest(unittest.TestCase):
    """API сам ничего не считает и не торгует: только файлы модуля (выбор
    владельца) и чтение состояния службы whale-autotrade."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        at._set_on(True, self.data)
        self.beat()

    def beat(self, ago_ms: int = 0, vault: bool = True) -> None:
        """Сигнал жизни службы (service.json): ago_ms назад, есть ли ключ хранилища."""
        with open(os.path.join(self.data, "service.json"), "w", encoding="utf-8") as f:
            json.dump({"at": int(time.time() * 1000) - ago_ms, "vault": vault}, f)

    def tearDown(self):
        self.tmp.cleanup()

    def test_module_files_only_for_owner(self):
        """Файлы модуля, что пишет API, — 600 (имена друзей, кошельки трейдеров), каталог — 700."""
        open(os.path.join(self.data, "accounts.lock"), "w").close()
        os.chmod(os.path.join(self.data, "accounts.lock"), 0o644)   # замок от прежней версии — закроется до 600
        with mock.patch.object(at, "_service", return_value=""), mock.patch("sys.stdout"):
            at.account_add({"name": "Саша", "key": "K1", "secret": "S1", "passphrase": "P1"}, self.data)
            at.kept_remove({"wallet": "0x" + "a" * 40}, self.data)
        with open(os.path.join(self.data, "switch.json.tmp"), "w", encoding="utf-8") as f:
            f.write("{}")   # временный от прежней записи — права всё равно 600
        os.chmod(os.path.join(self.data, "switch.json.tmp"), 0o644)   # проверка: запись закроет до 600
        at._set_on(False, self.data)
        for name in ("switch.json", "accounts.json", "kept_removed.json", "accounts.lock"):
            self.assertEqual(os.stat(os.path.join(self.data, name)).st_mode & 0o777, 0o600, name)
        with tempfile.TemporaryDirectory() as d:
            at._set_on(True, os.path.join(d, "new"))
            self.assertEqual(os.stat(os.path.join(d, "new")).st_mode & 0o777, 0o700)
            with at._reg_lock(os.path.join(d, "locked")):   # замок списка друзей создаёт каталог — тоже 700
                pass
            self.assertEqual(os.stat(os.path.join(d, "locked")).st_mode & 0o777, 0o700)

    def test_leaders_from_service_state_cleaned(self):
        """Трейдеры на сутки из state.json службы — по договору: мусорные строки —
        без них, испорченный блок — нет списка (вкладка его просто не рисует)."""
        os.makedirs(os.path.join(self.data, "live"), exist_ok=True)
        path = os.path.join(self.data, "live", "state.json")
        top = [{"wallet": "0x" + "a" * 80, "trades": 12, "wins": 11, "pnl": 5.5, "hold_h": 6.5}, {"wallet": 5}, "x",
               {"wallet": "0xb", "trades": "много", "wins": 1, "pnl": 1, "hold_h": 1},
               {"wallet": "0xc", "trades": 3, "wins": 3, "pnl": 1}]   # без самой долгой позиции — не по договору
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "leaders": {"day": 86_400_000, "count": 1, "wallets": 9, "top": top}}, f)
        got = at.live(self.data)["leaders"]
        self.assertEqual(got, {"day": 86_400_000, "count": 1, "wallets": 9,
                               "top": [{"wallet": "0x" + "a" * 64, "trades": 12.0, "wins": 11.0, "pnl": 5.5, "hold_h": 6.5}]})
        funnel = {"steps": [["все", 9], ["x" * 100, 3.0], [1, 2], ["мусор", "2"], ["три", 1, 2], "x", ["nan", float("nan")]],
                  "without": [["без ликвидаций", 2]]}
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "leaders": {"day": 86_400_000, "count": 1, "wallets": 9, "top": [], "funnel": funnel}}, f)
        self.assertEqual(at.live(self.data)["leaders"]["funnel"],
                         {"steps": [["все", 9], ["x" * 80, 3]], "without": [["без ликвидаций", 2]]},
                         "отбор по шагам — только [название, число]")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "leaders": {"day": 86_400_000, "count": 1, "wallets": 9, "top": [], "funnel": [1]}}, f)
        self.assertNotIn("funnel", at.live(self.data)["leaders"], "испорченный — без него")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "leaders": {"day": 86_400_000, "count": 1, "wallets": 9, "top": [],
                                                   "funnel": {"steps": [["a", i] for i in range(30)]}}}, f)
        self.assertEqual(at.live(self.data)["leaders"]["funnel"], {"steps": [["a", i] for i in range(24)], "without": []},
                         "шагов — до 24 (правил отбора 13, 11.12.2026)")
        top = [{"wallet": "0xa", "trades": 30, "wins": 20, "pnl": 9.5, "hold_h": 2.0, "entries": 30, "dsr": 87.4, "edge": 0.84,
                "roi": 41.2, "worst": 6.3, "twin": "0x" + "b" * 70, "short": 1.0},
               {"wallet": "0xc", "trades": 1, "wins": 1, "pnl": 1.0, "hold_h": 1.0, "dsr": "много", "edge": None, "twin": 5},
               {"wallet": "0xd", "trades": 1, "wins": 1, "pnl": 1.0, "hold_h": 1.0, "twin": "", "hl": "да"}]
        top[0]["hl"], top[1]["hl"] = "ok", "wait"
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "leaders": {"day": 86_400_000, "count": 3, "wallets": 9, "top": top}}, f)
        self.assertEqual(at.live(self.data)["leaders"]["top"],
                         [{"wallet": "0xa", "trades": 30.0, "wins": 20.0, "pnl": 9.5, "hold_h": 2.0, "entries": 30.0, "dsr": 87.4,
                           "edge": 0.84, "roi": 41.2, "worst": 6.3, "twin": "0x" + "b" * 64, "hl": "ok"},
                          {"wallet": "0xc", "trades": 1.0, "wins": 1.0, "pnl": 1.0, "hold_h": 1.0, "hl": "wait"},
                          {"wallet": "0xd", "trades": 1.0, "wins": 1.0, "pnl": 1.0, "hold_h": 1.0}],
                         "кандидат: позиции, умение, ход, ROI, худшая позиция, «похож на» и перепроверка — числа, адрес, ok/wait; мусор — без них")
        self.assertNotIn("hl_out", at.live(self.data)["leaders"], "перепроверки нет — без неё")
        self.assertNotIn("near_out", at.live(self.data)["leaders"])
        out = [{"wallet": "0x" + "e" * 70, "fails": ["без ликвидаций", 5, "я" * 200]}, {"wallet": 5, "fails": []},
               {"wallet": "0xf", "fails": "все"}, "мусор"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "leaders": {"day": 86_400_000, "count": 3, "wallets": 9, "hl_ok": 1, "hl_wait": "x", "hl_out": out,
                                                   "hl_near": 1, "near_total": 3, "near_wait": 2,
                                                   "near_out": [{"wallet": "0x" + "a" * 70, "rule": "п" * 200, "fails": ["без ликвидаций", 5]},
                                                                {"wallet": "0xb", "rule": 5, "fails": []}, {"wallet": "0xc", "rule": "п", "fails": "все"},
                                                                {"wallet": 5, "rule": "п", "fails": []}, "мусор"],
                                                   "top": [{"wallet": "0xn", "trades": 1, "wins": 1, "pnl": 1.0, "hold_h": 1.0,
                                                            "near": "я" * 200},
                                                           {"wallet": "0xo", "trades": 1, "wins": 1, "pnl": 1.0, "hold_h": 1.0, "near": 5}]}}, f)
        ld = at.live(self.data)["leaders"]
        self.assertEqual(([t.get("near") for t in ld["top"]], ld["hl_near"], ld["near_total"], ld["near_wait"]), (["я" * 120, None], 1, 3, 2),
                         "пограничные: правило — строка до 120; счётчики — числа")
        self.assertEqual((ld["hl_ok"], "hl_wait" in ld, ld["hl_out"]), (1, False, [{"wallet": "0x" + "e" * 64, "fails": ["без ликвидаций", "я" * 120]}]),
                         "отсеянные по Hyperliquid: кошелёк и правила-строки; мусор — без них")
        self.assertEqual(ld["near_out"], [{"wallet": "0x" + "a" * 64, "rule": "п" * 120, "fails": ["без ликвидаций"]}],
                         "пограничные, не прошедшие сверку: кошелёк, правило базы, причины; мусор — без них")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "leaders": {"day": "вчера"}}, f)
        self.assertIsNone(at.live(self.data)["leaders"])

    def test_api_never_starts_processes(self):
        # Бэктест в API ронял её по памяти (oom-kill): в модуле API нет ни
        # процессов, ни потоков — только файлы.
        with open(at.__file__, encoding="utf-8") as f:
            code = f.read()
        for word in ("subprocess", "threading", "Popen"):
            self.assertNotIn(word, code)

    def test_live_trading_state_and_stats(self):
        # Службы реальной торговли нет — live нет, этап — бэктест.
        self.assertIsNone(at.live(self.data))
        self.assertIsNone(at.status(self.data)["live"])
        d = os.path.join(self.data, "live")
        os.makedirs(d, exist_ok=True)
        now = 1_800_000_000
        st = {"heartbeat": now * 1000 - 30_000, "simulated": False, "equity": 10_088.5, "error": "",
              "opens": [{"coin": "ETH", "inst": "ETH-USDT-SWAP", "side": -1, "opened": now * 1000 - 3_600_000, "px": 3000,
                         "size": 33.3, "notional": 9990, "upl": -12.0, "wallet": "0xa"}],
              "positions": [{"instId": "ETH-USDT-SWAP", "pos": "-3"}], "events": [f"e{i}" for i in range(30)]}
        with open(os.path.join(d, "state.json"), "w") as f:
            json.dump(st, f)
        with open(os.path.join(d, "trades.jsonl"), "w") as f:
            # Как пишет служба (autotrade_live._record_close).
            f.writelines(json.dumps({"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "pnl": p,
                                     "opened": (now - 86_400 * 2) * 1000 + i, "closed": (now - 86_400) * 1000 + i,
                                     "px_in": 100_000.0, "px_out": 101_000.0, "size": 10, "notional": 10_000,
                                     "fee": -9, "funding": -1, "why": "трейдер вышел", "wallet": "0xa"}) + "\n"
                         for i, p in enumerate([77.0, 77.0, -270.0, 77.0]))
            f.write(json.dumps({"coin": "BTC", "pnl": "77"}) + "\n")  # не по договору — пропускается
            f.write("испорчено\n")
        lv = at.live(self.data, now=now)
        self.assertTrue(lv["alive"])
        self.assertFalse(lv["simulated"])
        s = lv["stats"]
        self.assertEqual((s["trades"], s["win_pct"], s["net"], s["max_dd"]), (4, 75.0, -39.0, 270.0))
        self.assertAlmostEqual(s["pf"], 231 / 270, places=3)
        self.assertEqual((s["per_day"], s["fees"], s["funding"]), (2.0, -36.0, -4.0))
        self.assertEqual(len(lv["events"]), 20)
        self.assertEqual([o["inst"] for o in lv["opens"]], ["ETH-USDT-SWAP"])
        self.assertIsNotNone(at.status(self.data)["live"])
        self.assertFalse(at.live(self.data, now=now + 600)["alive"])  # служба молчит 10 минут — не жива
        # В ответе — ни одного ключа: их в каталоге модуля нет по устройству.
        self.assertNotIn("OKX_API", json.dumps(at.status(self.data)))

    def test_live_keeps_last_50_trades_and_only_week_long_exclusions(self):
        d = os.path.join(self.data, "live")
        os.makedirs(d, exist_ok=True)
        now = 1_800_000_000
        st = {"heartbeat": now * 1000, "blocked": {
            "STX-USDT-SWAP": {"at": now * 1000, "why": "50124", "permanent": True},
            "BTC-USDT-SWAP": {"at": now * 1000, "why": "51008 мало маржи", "permanent": False}}}
        with open(os.path.join(d, "state.json"), "w") as f:
            json.dump(st, f)
        with open(os.path.join(d, "trades.jsonl"), "w") as f:
            f.writelines(json.dumps({"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "pnl": 1.0, "opened": i,
                                     "closed": i + 1, "px_in": 1.0, "px_out": 1.01, "why": "трейдер вышел"}) + "\n" for i in range(60))
        lv = at.live(self.data, now=now)
        self.assertEqual((len(lv["trades"]), lv["trades"][-1]["opened"], lv["stats"]["trades"]), (50, 59, 60))
        self.assertEqual(list(lv["blocked"]), ["STX-USDT-SWAP"])  # 15-минутная пауза — не «исключена»
        self.assertEqual(at.live(self.data, now=now + 8 * 86_400)["blocked"], [], "неделя прошла — не исключена")

    def test_open_position_fields(self):
        """Позиция бота во вкладку: трейдер, маржа, плечо, цена и доход; трейдер
        вышел — причина выхода; мусор в полях — без них; поля прежних версий
        (тейк, стоп, киты) и копия трейдера во вкладку не уходят."""
        d = os.path.join(self.data, "live")
        os.makedirs(d, exist_ok=True)
        op = {"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "opened": 1, "px": 100.0, "size": 1.0, "notional": 100.0,
              "mark": 101.0, "upl": 1.0, "margin_pct": 18.5, "lev": 10, "wallet": "0x" + "a" * 70, "td": "isolated",
              "slot": 2, "slot_cap": 4200.0, "copy": {"wallet": "0xa", "his0": 1}, "tp": 101.0, "stop": 99.0, "whales": 2, "fade": True}
        for ex, want, maker in (({"at": 1, "why": "трейдер вышел"}, "трейдер вышел", None),
                                ({"why": "вышел", "maker": {"until": 5, "cl": "wtxm1"}}, "вышел", True),
                                ({"why": "вышел", "maker": {"until": 5, "done": True}}, "вышел", None),
                                ({"why": "вышел", "maker": "мусор"}, "вышел", None),
                                ("мусор", None, None), ({"why": 5, "maker": {}}, None, None), (None, None, None)):
            with open(os.path.join(d, "state.json"), "w") as f:
                json.dump({"heartbeat": 1, "opens": [{**op, **({"exit": ex} if ex is not None else {})}]}, f)
            got = at.live(self.data, now=1)["opens"][0]
            self.assertEqual((got.get("exit_why"), got.get("exit_maker")), (want, maker), ex)
        self.assertEqual(got, {"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "opened": 1.0, "px": 100.0, "notional": 100.0,
                               "mark": 101.0, "upl": 1.0, "margin_pct": 18.5, "lev": 10.0, "wallet": "0x" + "a" * 64,
                               "td": "isolated", "slot": 2, "slot_cap": 4200.0})
        for bad in ("1", True, -1, 100, 1.5, None):
            with open(os.path.join(d, "state.json"), "w") as f:
                json.dump({"heartbeat": 1, "opens": [{**op, "mark": "мусор", "lev": None, "wallet": "", "td": "мусор",
                                                      "slot": bad, "slot_cap": "x"}]}, f)
            got = at.live(self.data, now=1)["opens"][0]
            self.assertEqual(("mark" in got, "lev" in got, "wallet" in got, "td" in got, "slot" in got, "slot_cap" in got, got["upl"]),
                             (False, False, False, False, False, False, 1.0), bad)
        # Цена ликвидации (оценка OKX) — во вкладку; не число, ноль, минус — нет.
        for liq, want in ((51234.5, 51234.5), (0, None), (-1, None), ("5", None), (True, None), (float("nan"), None)):
            with open(os.path.join(d, "state.json"), "w") as f:
                json.dump({"heartbeat": 1, "opens": [{**op, "liq": liq}]}, f)
            self.assertEqual(at.live(self.data, now=1)["opens"][0].get("liq"), want, liq)

    def test_scan_round_robin_status(self):
        """Опрос отобранных на Hyperliquid по кругу — во вкладку: кто последний,
        когда, удачно ли, сколько в круге; мусор — нет."""
        d = os.path.join(self.data, "live")
        os.makedirs(d, exist_ok=True)
        sc = {"at": 1_800_000, "wallet": "0x" + "b" * 70, "wallets": 14, "hot": 2, "ok": True, "extra": 1}
        for raw, want in ((sc, {"at": 1_800_000, "wallet": "0x" + "b" * 64, "wallets": 14, "hot": 2, "ok": True}),
                          ({**sc, "ok": "да"}, {"at": 1_800_000, "wallet": "0x" + "b" * 64, "wallets": 14, "hot": 2, "ok": False}),
                          ({**sc, "hot": -3}, {"at": 1_800_000, "wallet": "0x" + "b" * 64, "wallets": 14, "hot": 0, "ok": True}),
                          ({**sc, "hot": "x", "wallet": ""}, {"at": 1_800_000, "wallet": "", "wallets": 14, "hot": 0, "ok": True}),
                          ({**sc, "wallet": 5}, None), ({**sc, "at": "x"}, None), ("мусор", None), (None, None),
                          # WebSocket Hyperliquid (15.12.2026): на связи ли, сколько подписок (не больше 10), последняя сделка.
                          ({**sc, "ws": {"on": True, "users": 7, "since": 5, "event": 1_799_000, "err": ""}},
                           {"at": 1_800_000, "wallet": "0x" + "b" * 64, "wallets": 14, "hot": 2, "ok": True,
                            "ws": {"on": True, "users": 7, "event": 1_799_000}}),
                          ({**sc, "ws": {"on": "да", "users": 99, "event": "x"}},
                           {"at": 1_800_000, "wallet": "0x" + "b" * 64, "wallets": 14, "hot": 2, "ok": True,
                            "ws": {"on": False, "users": 10, "event": 0}}),
                          ({**sc, "ws": {"users": -2, "event": -5}},
                           {"at": 1_800_000, "wallet": "0x" + "b" * 64, "wallets": 14, "hot": 2, "ok": True,
                            "ws": {"on": False, "users": 0, "event": 0}}),
                          ({**sc, "ws": "мусор"}, {"at": 1_800_000, "wallet": "0x" + "b" * 64, "wallets": 14, "hot": 2, "ok": True})):
            with open(os.path.join(d, "state.json"), "w") as f:
                json.dump({"heartbeat": 1, **({"scan": raw} if raw is not None else {})}, f)
            self.assertEqual(at.live(self.data, now=1)["scan"], want, raw)

    def test_bot_positions(self):
        """Позиции бота (opens): испорченная — не в ответ; больше 12 записей
        (OPENS_KEEP службы) — нет."""
        d = os.path.join(self.data, "live")
        os.makedirs(d, exist_ok=True)
        op = {"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "opened": 1, "px": 100.0, "size": 1.0, "notional": 100.0}
        coins = [f"C{i}" for i in range(14)]
        many = [{**op, "coin": c, "inst": f"{c}-USDT-SWAP"} for c in coins]
        for st, want in (({"opens": [*many[:1], {"coin": "X"}, {**op, "size": "1"}, *many[1:]]}, coins[:12]),
                         ({"opens": many[:3]}, coins[:3]), ({"opens": "мусор"}, []), ({}, [])):
            with open(os.path.join(d, "state.json"), "w") as f:
                json.dump({"heartbeat": 1, **st}, f)
            got = at.live(self.data, now=1)
            self.assertEqual([o["coin"] for o in got["opens"]], want, st)

    def test_pending_entry(self):
        """Рыночный ордер входа ещё проверяется — во вкладку бумага, сторона,
        цена OKX на решении и когда отправлен; мусор — нет."""
        d = os.path.join(self.data, "live")
        os.makedirs(d, exist_ok=True)
        e = {"inst": "SOL-USDT-SWAP", "side": -1, "last": 150.5, "at": 1_800_000, "cl": "wtin1", "ordered": "3", "copy": {}}
        for ent, want in ((e, {"inst": "SOL-USDT-SWAP", "side": -1, "px": 150.5, "at": 1_800_000}),
                          ({**e, "last": None}, None), ({**e, "last": "150.5"}, None), ({**e, "last": float("nan")}, None),
                          ({**e, "side": 2}, None), ({**e, "at": "x"}, None),
                          ({**e, "inst": 5}, None), ({**e, "last": -1}, None), ({**e, "last": 0}, None), ("мусор", None)):
            with open(os.path.join(d, "state.json"), "w") as f:
                json.dump({"heartbeat": 1, "entering": ent}, f)
            self.assertEqual(at.live(self.data, now=1)["pending"], want, ent)

    def test_key_problem_and_skips_of_the_day(self):
        """Запрет ключу (50124) — строкой во вкладку; пропуски по причинам —
        сумма часов за последние сутки, мусор и старше суток — не считаются."""
        d = os.path.join(self.data, "live")
        os.makedirs(d, exist_ok=True)
        now = 1_800_000_000
        h = now * 1000 // 3_600_000 * 3_600_000
        with open(os.path.join(d, "state.json"), "w") as f:
            json.dump({"heartbeat": now * 1000, "key_problem": {"at": now * 1000, "why": "OKX 50124: закрыт рынок"},
                       "skips": {str(h): {"market": 5, "chase": 1}, str(h - 3_600_000): {"market": 2, "bad": "x"},
                                 str(h - 30 * 3_600_000): {"market": 50}, "мусор": {"market": 9}, str(h - 1): 5}}, f)
        lv = at.live(self.data, now=now)
        self.assertEqual(lv["key_problem"], "OKX 50124: закрыт рынок")
        self.assertEqual(lv["skips_24h"], {"market": 7, "chase": 1})
        self.assertEqual(list(lv["skips_24h"]), ["market", "chase"], "по убыванию")
        with open(os.path.join(d, "state.json"), "w") as f:
            json.dump({"heartbeat": now * 1000, "key_problem": "строка", "skips": [1]}, f)
        lv = at.live(self.data, now=now)
        self.assertEqual((lv["key_problem"], lv["skips_24h"]), ("", {}))

    def test_corrupted_service_files_are_not_500(self):
        """Файлы службы испорчены (обрыв записи, правка руками): ответ —
        по договору, без 500 («нет связи» во вкладке)."""
        d = os.path.join(self.data, "live")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "state.json"), "w") as f:
            json.dump({"heartbeat": "x", "positions": [{"instId": 7, "upl": 1}, {"instId": "BTC-USDT-SWAP", "upl": None},
                                                       {"instId": "ETH-USDT-SWAP", "upl": 1.5}, "мусор"]}, f)
        lv = at.live(self.data, now=1_800_000_000)
        self.assertEqual(lv["heartbeat"], 0)
        with open(os.path.join(d, "state.json"), "w") as f:
            json.dump({"heartbeat": 1e300}, f)
        self.assertEqual(at.live(self.data, now=1_800_000_000)["heartbeat"], 0, "1e300 — не время")
        self.assertEqual(lv["positions"], [{"instId": "BTC-USDT-SWAP"}, {"instId": "ETH-USDT-SWAP", "upl": "1.5"}])
        at.status(self.data)

    def test_switch_is_off_by_default_and_persists(self):
        other = os.path.join(self.tmp.name, "fresh")
        self.assertFalse(at.is_on(other))
        self.assertFalse(at.status(other)["on"])
        os.makedirs(other)
        with open(os.path.join(other, "switch.json"), "w") as f:
            f.write("{bad")
        self.assertFalse(at.is_on(other))
        with mock.patch("sys.stdout", io.StringIO()):
            at.stop_cmd(self.data)
        self.assertFalse(at.is_on(self.data))
        with mock.patch("sys.stdout", io.StringIO()):
            st = at.start_cmd(self.data)
        self.assertTrue(st["on"])
        self.assertEqual(set(st) & {"backtest", "running", "progress", "next"}, set(), "бэктеста нет — и в ответе")
        self.assertFalse(os.path.exists(os.path.join(self.data, "run.request")), "«Старт» пересчёт не заказывает")
        self.assertTrue(at.is_on(self.data))

    KEY = {"key": "ak", "secret": "sk", "passphrase": "pp"}  # noqa: RUF012 — только читается

    def add_friend(self, out: io.StringIO | None = None) -> tuple[dict, str]:
        """Друг «Саша» добавлен (служба жива): его запись в списке и каталог счёта."""
        with mock.patch("sys.stdout", out or io.StringIO()):
            self.assertEqual(at.account_add({"name": " Саша ", **self.KEY, "x": 1}, self.data)["ok"], True)
        [a] = at.status(self.data)["accounts"]
        return a, os.path.join(self.data, "accounts", a["id"])

    def test_friend_detail_stats_history_positions(self):
        """Разворот друга: статистика по всем его сделкам (испорченная строка
        — без неё), кривая итога, история — последние ACCOUNT_TRADES с
        трейдером, позиции бота и журнал по его счёту; чужой или неверный id
        — not_found; ключей в ответе нет."""
        a, home = self.add_friend()
        os.makedirs(os.path.join(home, "live"), exist_ok=True)
        w = "0x" + "c" * 40
        rows = [{"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "why": "трейдер вышел", "opened": 1000 + i,
                 "closed": 2000 + i, "px_in": 100.0, "px_out": 101.0, "pnl": 3.0 if i % 3 else -1.0, "fee": 0.1,
                 "wallet": w} for i in range(at.ACCOUNT_TRADES + 5)]
        with open(os.path.join(home, "live", "trades.jsonl"), "w", encoding="utf-8") as f:
            f.write("{мусор\n" + "".join(json.dumps(r) + "\n" for r in rows))
        with open(os.path.join(home, "live", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"opens": [{"coin": "ETH", "inst": "ETH-USDT-SWAP", "side": -1, "opened": 5, "px": 3000.0,
                                  "size": 1.0, "notional": 300.0, "wallet": w, "td": "cross"}, {"coin": 1}],
                       "events": ["вход ETH", 7]}, f)
        d = at.account_detail(a["id"], self.data, now=1.0)
        self.assertEqual((d["ok"], d["id"], d["stats"]["trades"], d["stats"]["fees"]), (True, a["id"], at.ACCOUNT_TRADES + 5, 20.5))
        self.assertEqual(d["stats"]["win_pct"], round(100 * sum(1 for r in rows if r["pnl"] > 0) / len(rows), 1))
        self.assertEqual(len(d["trades"]), at.ACCOUNT_TRADES)
        self.assertEqual((d["trades"][-1]["closed"], d["trades"][-1]["wallet"]), (2000 + at.ACCOUNT_TRADES + 4, w))
        self.assertNotIn("fee", d["trades"][0])
        self.assertEqual(len(d["equity_curve"]), at.ACCOUNT_TRADES + 5)
        self.assertEqual([(o["inst"], o["td"]) for o in d["opens"]], [("ETH-USDT-SWAP", "cross")])
        self.assertEqual(d["events"], ["вход ETH"])
        self.assertNotIn("secret", json.dumps(d).lower())
        for bad in ("ffffffff", "../x", "", 5):
            self.assertEqual(at.account_detail(bad, self.data), {"ok": False, "error": "not_found"}, bad)  # type: ignore[arg-type]
        shutil.rmtree(os.path.join(home, "live"))
        empty = at.account_detail(a["id"], self.data)
        self.assertEqual((empty["stats"]["trades"], empty["trades"], empty["opens"], empty["events"]), (0, [], [], []))

    def test_write_failures_and_spoiled_files_never_raise(self):
        """Диск не принял запись или файл службы испорчен — ответ с причиной
        (no_write) или пустое, а не исключение в API (уровень карточки халвинга)."""
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
                json.dump([1], f)
            self.assertEqual(at.kept(self.data), [], "не объект — пусто")
            os.makedirs(os.path.join(self.data, "live"), exist_ok=True)
            with open(os.path.join(self.data, "live", "state.json"), "w", encoding="utf-8") as f:
                json.dump([1], f)
            self.assertIsNone(at.live(self.data), "не объект — службы как нет")
            with mock.patch.object(at.os, "replace", side_effect=OSError(28, "нет места")):
                self.assertEqual(at.kept_remove({"wallet": "0x" + "a" * 40}, self.data), {"ok": False, "error": "no_write"})
            path = os.path.join(self.data, "t.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"pnl": 1}\n')
            with mock.patch("builtins.open", side_effect=OSError(5, "сбой чтения")):
                self.assertEqual(at._trades_sum(path), (0, 0.0))
            self.assertEqual(at._trades_sum(path), (1, 1.0), "прочитался — и в память")
            a, home = self.add_friend()
            with mock.patch.object(at, "_write_inbox", side_effect=OSError(28, "нет места")):
                self.assertEqual(at.account_key({"id": a["id"], **self.KEY}, self.data), {"ok": False, "error": "no_write"})
            refused = {"ok": False, "error": "no_write"}
            with mock.patch.object(at, "_try_set", return_value=refused):
                self.assertEqual(at.account_switch({"id": a["id"]}, True, self.data), refused)
                self.assertEqual(at.account_switch_all(True, self.data), refused)
            with mock.patch.object(at, "_save_registry", side_effect=OSError(28, "нет места")):
                self.assertEqual(at.account_remove({"id": a["id"]}, self.data), refused)
            self.assertTrue(os.path.isdir(home), "не сохранили список — каталог друга цел")
        self.assertIn("не записать", out.getvalue())

    def test_stale_inbox_tmp_and_empty_trades(self):
        """Обрывок прошлой записи ключа (key.inbox.tmp) — заменяется новым;
        пустой файл сделок удалённого друга — в историю не переносится."""
        with mock.patch("sys.stdout", io.StringIO()):
            a, home = self.add_friend()
            with open(os.path.join(home, "key.inbox.tmp"), "w", encoding="utf-8") as f:
                f.write("обрывок")
            at._write_inbox(self.data, a["id"], {"key": "k", "secret": "s", "passphrase": "p"})
            self.assertFalse(os.path.exists(os.path.join(home, "key.inbox.tmp")))
            with open(os.path.join(home, "key.inbox"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["key"], "k")
            at.account_switch({"id": a["id"]}, False, self.data)
            os.makedirs(os.path.join(home, "live"), exist_ok=True)
            open(os.path.join(home, "live", "trades.jsonl"), "w").close()   # пустой
            self.assertEqual(at.account_remove({"id": a["id"]}, self.data)["accounts"], [])
            self.assertFalse(os.path.exists(os.path.join(self.data, at.KEPT_HISTORY)))

    def test_kept_traders_list_and_manual_removal(self):
        """Сохранённые трейдеры — из kept.json службы, по договору (мусорные
        строки — без них); удалить — только годный кошелёк; удалённый
        пропадает из ответа сразу, а не через минуту (когда служба
        пересчитает), — а сохранённый снова после удаления (служба
        пересчитала позже: владелец добавил снова) — виден."""
        w, v = "0x" + "a" * 40, "0x" + "b" * 40
        row = {"trades": 9, "wins": 8, "pnl": 42.567, "accounts": 2, "since": 100}
        with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
            json.dump({"at": 1000, "kept": [{"wallet": w, **row}, {"wallet": v, **row}, {"wallet": "../x", **row},
                                            {"wallet": "0x" + "c" * 40, "trades": "много"}, "мусор"]}, f)
        self.assertEqual(at.kept(self.data), [{"wallet": w, **row, "pnl": 42.57}, {"wallet": v, **row, "pnl": 42.57}])
        with mock.patch("sys.stdout", io.StringIO()):
            for bad in ({}, {"wallet": "0x12"}, {"wallet": "../../etc"}, {"wallet": 5}):
                self.assertEqual(at.kept_remove(bad, self.data), {"ok": False, "error": "bad_wallet"}, bad)
            got = at.kept_remove({"wallet": w}, self.data)
        self.assertEqual([k["wallet"] for k in got["kept"]], [v], "удалённый — сразу без него")
        with open(os.path.join(self.data, "kept_removed.json"), encoding="utf-8") as f:
            self.assertIn(w, json.load(f))
        with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
            json.dump({"at": int(time.time() * 1000) + 60_000, "kept": [{"wallet": w, **row}]}, f)
        self.assertEqual([k["wallet"] for k in at.kept(self.data)], [w], "снова сохранён — виден")
        os.remove(os.path.join(self.data, "kept.json"))
        self.assertEqual(at.kept(self.data), [])

    def test_kept_last_trade_from_service_and_profile(self):
        """Последняя сделка сохранённого (06.12.2026): позднее из двух — опрос
        службы (last_trades.json) и профиль Hyperliquid (fills.to); нет ни
        того, ни другого — без поля; мусор — мимо."""
        w, v, u = "0x" + "a" * 40, "0x" + "b" * 40, "0x" + "c" * 40
        row = {"trades": 1, "wins": 1, "pnl": 1.0, "accounts": 1, "since": 5}
        with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
            json.dump({"at": 1, "kept": [{"wallet": x, **row} for x in (w, v, u)]}, f)
        with open(os.path.join(self.data, "last_trades.json"), "w", encoding="utf-8") as f:
            json.dump({w: 5000, v: 100, "../x": 9}, f)
        with open(os.path.join(self.data, "profiles.json"), "w", encoding="utf-8") as f:
            json.dump({"traders": {w: {"fills": {"to": 4000}}, v: {"fills": {"to": 7000}}, u: {"fills": "мусор"},
                                   "../y": {"fills": {"to": 1}}}}, f)
        got = {k["wallet"]: k.get("last") for k in at.kept(self.data)}
        self.assertEqual(got, {w: 5000, v: 7000, u: None}, "позднее из двух; нет — без поля")
        with open(os.path.join(self.data, "profiles.json"), "w", encoding="utf-8") as f:
            f.write("[испорчен")
        self.assertEqual(at.kept(self.data)[0]["last"], 5000, "профиль испорчен — по опросу службы")
        with open(os.path.join(self.data, "profiles.json"), "w", encoding="utf-8") as f:
            json.dump({"traders": "мусор"}, f)
        self.assertEqual(at.kept(self.data)[0]["last"], 5000, "профили — не словарь: по опросу службы")

    def test_owner_wallet_in_lower_case(self):
        """Кошелёк из запроса владельца — в нижнем регистре (служба и Hyperliquid
        пишут адреса так): сохранить, удалить, бан и снятие бана — по одному ключу."""
        w = "0xABCDEF0123456789abcdef0123456789ABCDEF01"
        with mock.patch("sys.stdout", io.StringIO()):
            at.kept_add({"wallet": w}, self.data)
            at.kept_ban({"wallet": w}, self.data)
        for name in ("kept_added.json", "kept_banned.json", "kept_removed.json"):
            with open(os.path.join(self.data, name), encoding="utf-8") as f:
                self.assertEqual(list(json.load(f)), [w.lower()], name)

    def test_kept_rating_by_futures(self):
        """Рейтинг сохранённых по фьючерсам за весь период (правила владельца
        06.12.2026: «винрейт, ROI и профит-фактор, спот не интересует», «за весь
        период его торгов»): винрейт и профит-фактор — по истории службы
        (perp_history.json), ROI — итог фьючерсов за всё время от среднего
        капитала (профиль); место по каждому из трёх, итог — по среднему месту
        (при равном — выше винрейт); ROI нет — ниже всех, профит-фактор без
        минусов — выше всех; истории нет (не догнана) или закрытий нет — после
        всех, без места."""
        ws = {n: "0x" + n * 40 for n in "abcdef97"}
        row = {"trades": 1, "wins": 1, "pnl": 1.0, "accounts": 1, "since": 5}
        with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
            json.dump({"at": 1, "kept": [{"wallet": w, **row} for w in ws.values()]}, f)

        def hist(closes, wins, plus, minus, at=9):
            return {"closes": closes, "wins": wins, "plus": plus, "minus": minus, "from": 7, "at": at}

        def prof(pnl, avg, v=3):
            return {"v": v, "portfolio": {"perpAllTime": {"pnl": pnl, "avg": avg}, "perpMonth": {"pnl": 1e9, "start": 1.0}}}
        histories = {ws["a"]: hist(10, 9, 30.0, 10.0),    # винрейт 90, PF 3
                     ws["b"]: hist(10, 10, 30.0, 0.0),    # винрейт 100, PF ∞
                     ws["c"]: hist(10, 8, 30.0, 20.0),    # винрейт 80, PF 1,5
                     ws["d"]: hist(10, 10, 30.0, 0.0, at=0),   # история ещё не догнана
                     ws["e"]: hist(0, 0, 0.0, 0.0),       # закрытий нет
                     ws["f"]: hist(20, 19, 20.0, 10.0),   # винрейт 95, PF 2
                     ws["7"]: hist(100, 99, 5.0, 10.0),   # «7»: винрейт 99, ROI +5, но PF 0,5 — в чистом убытке
                     ws["9"]: hist(10, 7, 20.0, 10.0)}    # «9»: винрейт 70, PF 2, но ROI −10 — в чистом убытке
        profiles = {ws["a"]: prof(50.0, 100.0), ws["b"]: prof(10.0, 100.0), ws["c"]: prof(200.0, 100.0),
                    ws["d"]: prof(1e6, 1.0), ws["f"]: prof(5.0, 0.0),   # f — капитала не было: ROI нет
                    ws["7"]: prof(5.0, 100.0), ws["9"]: prof(-10.0, 100.0)}
        with open(os.path.join(self.data, "perp_history.json"), "w", encoding="utf-8") as f:
            json.dump({"traders": histories}, f)
        with open(os.path.join(self.data, "profiles.json"), "w", encoding="utf-8") as f:
            json.dump({"traders": profiles}, f)
        got = at.kept(self.data)
        self.assertEqual([k["wallet"][2] for k in got], ["b", "a", "f", "c", "7", "9", "d", "e"],
                         "места: b (1, 3, 1), a (3, 2, 2), f (2, 4, 3) и c (4, 1, 4) — равно, выше винрейт; в чистом "
                         "убытке — после прибыльных, хоть винрейт 7 и выше всех (07.12.2026), между собой — по трём: "
                         "7 (1, 1, 2) выше 9 (2, 2, 1); без рейтинга — после всех")
        self.assertEqual([k.get("perp") for k in got],
                         [{"closes": 10, "wr": 100.0, "from": 7, "roi": 10.0, "pf": None, "loss": False, "place": 1},
                          {"closes": 10, "wr": 90.0, "from": 7, "roi": 50.0, "pf": 3.0, "loss": False, "place": 2},
                          {"closes": 20, "wr": 95.0, "from": 7, "roi": None, "pf": 2.0, "loss": False, "place": 3},
                          {"closes": 10, "wr": 80.0, "from": 7, "roi": 200.0, "pf": 1.5, "loss": False, "place": 4},
                          {"closes": 100, "wr": 99.0, "from": 7, "roi": 5.0, "pf": 0.5, "loss": True, "place": 5},
                          {"closes": 10, "wr": 70.0, "from": 7, "roi": -10.0, "pf": 2.0, "loss": True, "place": 6}, None, None])
        self.assertIsNone(at._perp_stats(prof(50.0, 100.0, v=2), hist(10, 9, 30.0, 10.0))["roi"],
                          "профиль прежнего вида (без среднего капитала) — ROI нет")
        self.assertEqual(at._perp_stats(None, hist(10, 9, 30.0, 10.0))["wr"], 90.0, "профиля нет — рейтинг по истории всё равно")
        for bad in (hist(10, 11, 30.0, 10.0), hist(10, -1, 30.0, 10.0), hist(10, 9, -1.0, 10.0), hist(10, 9, 30.0, -1.0)):
            self.assertIsNone(at._perp_stats(None, bad), f"порча истории — без места: {bad}")

    def test_kept_account_age_from_first_perp_trade(self):
        """Сколько дней счёту сохранённого (правило владельца 06.12.2026): первая
        фьючерсная сделка — из профиля Hyperliquid (служба: first); нет или
        мусор — без поля."""
        w, v, u = "0x" + "a" * 40, "0x" + "b" * 40, "0x" + "c" * 40
        row = {"trades": 1, "wins": 1, "pnl": 1.0, "accounts": 1, "since": 5}
        with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
            json.dump({"at": 1, "kept": [{"wallet": x, **row} for x in (w, v, u)]}, f)
        with open(os.path.join(self.data, "profiles.json"), "w", encoding="utf-8") as f:
            json.dump({"traders": {w: {"first": 1_700_000_000_000}, v: {"first": "давно"}, u: "мусор"}}, f)
        got = {k["wallet"]: k.get("first") for k in at.kept(self.data)}
        self.assertEqual(got, {w: 1_700_000_000_000, v: None, u: None})

    def test_kept_selection_card_from_hyperliquid(self):
        """Карточка отбора сохранённого (правило владельца 11.12.2026: «всю инфу
        хочу видеть», данные — с Hyperliquid): из kept_cards.json службы —
        числа как у кандидата, какие правила не прошёл бы, сутки, «не всё
        окно»; без суток или мусор — без карточки. В развороте: кандидат —
        его карточка отбора, не кандидат — карточка сохранённого."""
        w, v, u, x = ("0x" + c * 40 for c in "abcd")
        row = {"trades": 1, "wins": 1, "pnl": 1.0, "accounts": 1, "since": 5}
        with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
            json.dump({"at": 1, "kept": [{"wallet": y, **row} for y in (w, v, u, x)]}, f)
        card = {"trades": 40, "wins": 30, "pnl": 120.5, "hold_h": 2.0, "entries": 40, "edge": 0.8, "roi": 12.5, "worst": 3.1, "deposits": 1,
                "sr": 0.21, "dsr": None, "fails": ["не скальпер: позиций короче 20 минут — меньше 50 %", 5, "я" * 200],
                "unsure": ["торгует от 60 дней", None], "day": 1_765_497_600_000, "capped": True, "from": 1_750_000_000_000,
                "v": 2, "src": "мусор", "short": "много"}
        with open(os.path.join(self.data, "kept_cards.json"), "w", encoding="utf-8") as f:
            json.dump({"at": 2, "traders": {w: card, v: {**card, "day": "вчера"}, u: "мусор",
                                            x: {"day": 7, "fails": "все", "unsure": 5, "capped": "да", "from": "вчера"}}}, f)
        got = {k["wallet"]: k.get("card") for k in at.kept(self.data)}
        self.assertEqual(got[w], {"trades": 40, "wins": 30, "pnl": 120.5, "hold_h": 2.0, "entries": 40, "edge": 0.8, "roi": 12.5, "deposits": 1,
                                  "worst": 3.1, "sr": 0.21, "fails": ["не скальпер: позиций короче 20 минут — меньше 50 %", "я" * 120],
                                  "unsure": ["торгует от 60 дней"], "day": 1_765_497_600_000, "from": 1_750_000_000_000,
                                  "capped": True},
                         "умение не посчитано — без поля; не строки — мимо, длинные — обрезаны; лишнее — мимо")
        self.assertEqual((got[v], got[u], got[x]), (None, None, {"fails": [], "unsure": [], "day": 7}))
        os.makedirs(os.path.join(self.data, "live"), exist_ok=True)
        with open(os.path.join(self.data, "live", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"leaders": {"top": [{"wallet": v, "trades": 3, "wins": 2, "pnl": 9.0, "dsr": 88.0}]}}, f)
        d = at.trader_detail(w, self.data, now=10)
        self.assertEqual((d["card"], d["kept"]["card"]), (got[w], got[w]), "не кандидат — карточка сохранённого")
        self.assertEqual(at.trader_detail(v, self.data, now=10)["card"], {"trades": 3, "wins": 2, "pnl": 9.0, "dsr": 88.0},
                         "кандидат — карточка из отбора")
        self.assertIsNone(at.trader_detail(u, self.data, now=10)["card"], "карточки нет нигде — нет")
        hl_v = {"day": 1_765_497_600_000, "v": 2, "entries": 71, "dsr": 61.1, "fails": ["без ликвидаций"], "unsure": []}
        with open(os.path.join(self.data, "kept_cards.json"), "w", encoding="utf-8") as f:
            json.dump({"traders": {v: hl_v}}, f)
        with open(os.path.join(self.data, "live", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"leaders": {"day": 1_765_497_600_000, "top": [{"wallet": v, "trades": 3, "wins": 2, "pnl": 9.0, "dsr": 88.0}]}}, f)
        self.assertEqual(at.trader_detail(v, self.data, now=10)["card"],
                         {"entries": 71, "dsr": 61.1, "fails": ["без ликвидаций"], "unsure": [], "day": 1_765_497_600_000},
                         "карточка по полным сделкам с Hyperliquid на сутки отбора — первой (база — сито, Hyperliquid — правда)")
        with open(os.path.join(self.data, "live", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"leaders": {"day": 1_765_584_000_000, "top": [{"wallet": v, "trades": 3, "wins": 2, "pnl": 9.0}]}}, f)
        self.assertEqual(at.trader_detail(v, self.data, now=10)["card"],
                         {"entries": 71, "dsr": 61.1, "fails": ["без ликвидаций"], "unsure": [], "day": 1_765_497_600_000},
                         "сверка — один раз (14.12.2026): и вчерашняя карточка Hyperliquid — первой")

    def test_bitget_own_account(self):
        """Свой счёт Bitget: служба не подключала — в ответе его нет, кнопка —
        no_bitget; подключала — состояние как у своего OKX и свой «Старт»/«Стоп»
        (отдельно от OKX); не записать — no_write."""
        self.assertIsNone(at.bitget(self.data))
        self.assertNotIn("bitget", at.status(self.data))
        self.assertEqual(at.bitget_cmd(True, self.data), {"ok": False, "error": "no_bitget"})
        os.makedirs(os.path.join(self.data, "bitget", "live"))   # обычный счёт Bitget (удалён 15.12.2026) — не он
        self.assertIsNone(at.bitget(self.data))
        home = os.path.join(self.data, at.BITGET_DIR)
        os.makedirs(os.path.join(home, "live"))
        self.assertEqual(at.bitget(self.data), {"on": False, "live": None}, "состояния ещё нет")
        with open(os.path.join(home, "live", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 5, "simulated": False, "equity": 1000.0, "venue": "Bitget"}, f)
        with mock.patch("sys.stdout", io.StringIO()) as out:
            got = at.bitget_cmd(True, self.data)
        self.assertIn("[AUTO] Bitget старт (владелец)", out.getvalue())
        self.assertEqual((got["bitget"]["on"], got["on"], got["bitget"]["live"]["simulated"], got["bitget"]["live"]["equity"]),
                         (True, at.is_on(self.data), False, 1000.0), "свой «Старт» Bitget — отдельно от OKX")
        self.assertEqual(oct(os.stat(os.path.join(home, "switch.json")).st_mode & 0o777), "0o600")
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertFalse(at.bitget_cmd(False, self.data)["bitget"]["on"])
            with mock.patch.object(at, "_set_on", side_effect=OSError("нет записи")):
                self.assertEqual(at.bitget_cmd(True, self.data)["error"], "no_write")
        self.assertEqual(at.BITGET_DIR, "bitget_elite", "на Bitget — только портфель элитного трейдера (15.12.2026)")

    def test_kept_add_from_picked(self):
        """Сохранить из отобранных (торгуем только с сохранёнными): только годный
        кошелёк; виден сразу (служба пересчитает в течение минуты); удалён
        позже — не виден; снова добавлен — виден;
        файл — 600."""
        w, v = "0x" + "d" * 40, "0x" + "e" * 40
        with mock.patch("sys.stdout", io.StringIO()):
            for bad in ({}, {"wallet": "0x12"}, {"wallet": 5}):
                self.assertEqual(at.kept_add(bad, self.data), {"ok": False, "error": "bad_wallet"}, bad)
            got = at.kept_add({"wallet": w}, self.data)
        self.assertEqual([(k["wallet"], k["trades"]) for k in got["kept"]], [(w, 0)])
        self.assertEqual(os.stat(os.path.join(self.data, "kept_added.json")).st_mode & 0o777, 0o600)
        with mock.patch("sys.stdout", io.StringIO()):
            at.kept_remove({"wallet": w}, self.data)
        self.assertEqual(at.kept(self.data), [], "удалён позже добавления — не сохранён")
        time.sleep(0.002)
        with mock.patch("sys.stdout", io.StringIO()):
            at.kept_add({"wallet": w}, self.data)
        self.assertEqual([k["wallet"] for k in at.kept(self.data)], [w], "добавлен снова — сохранён")
        row = {"trades": 1, "wins": 1, "pnl": 2.0, "accounts": 1, "since": 5}
        with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
            json.dump({"at": int(time.time() * 1000) + 60_000, "kept": [{"wallet": w, **row}, {"wallet": v, **row}]}, f)
        self.assertEqual([k["wallet"] for k in at.kept(self.data)], [w, v], "служба пересчитала — из её списка")
        with mock.patch("sys.stdout", io.StringIO()), mock.patch.object(at, "_write_json", side_effect=OSError(28, "нет места")):
            self.assertEqual(at.kept_add({"wallet": v}, self.data), {"ok": False, "error": "no_write"})

    def test_ban_candidate_and_unban(self):
        """Бан кандидата (правило владельца 06.12.2026): только годный кошелёк;
        из отобранных во вкладке — сразу (служба вычеркнет в течение минуты);
        был сохранён — удалён; список бана — новые первыми, файл — 600; снять
        бан — снова в отобранных, но не в сохранённых; «В сохранённые» снимает бан."""
        w, v = "0xb1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0", "0x" + "e" * 40
        os.makedirs(os.path.join(self.data, "live"), exist_ok=True)
        shutil.copy(os.path.join(os.path.dirname(__file__), "fixtures", "autotrade_live_state.json"),
                    os.path.join(self.data, "live", "state.json"))
        top = lambda r: [t["wallet"] for t in r["live"]["leaders"]["top"]]   # noqa: E731
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertIn(w, top(at.status(self.data)))
            at.kept_add({"wallet": w}, self.data)
            for bad in ({}, {"wallet": "0x12"}, {"wallet": 5}):
                self.assertEqual(at.kept_ban(bad, self.data), {"ok": False, "error": "bad_wallet"}, bad)
                self.assertEqual(at.kept_unban(bad, self.data), {"ok": False, "error": "bad_wallet"}, bad)
            time.sleep(0.002)
            got = at.kept_ban({"wallet": w}, self.data)
            self.assertNotIn(w, top(got), "забанен — из кандидатов сразу")
            lead = got["live"]["leaders"]
            self.assertEqual((lead["count"], lead["banned"], lead["hl_ok"], lead["hl_wait"]), (2, 2, 0, 1),
                             "и в счётчиках: отобранных меньше, в бане больше, подтверждённых по Hyperliquid меньше")
            self.assertEqual({k: v for k, v in at.status(self.data)["live"]["leaders"].items() if k in ("count", "banned")},
                             {"count": 2, "banned": 2}, "повторный ответ — те же счётчики")
            state = os.path.join(self.data, "live", "state.json")
            with open(state, encoding="utf-8") as f:
                st = json.load(f)
            del st["leaders"]["hl_ok"], st["leaders"]["hl_wait"]
            with open(state, "w", encoding="utf-8") as f:
                json.dump(st, f)
            self.assertNotIn("hl_ok", at.status(self.data)["live"]["leaders"], "перепроверки нет — и её счётчиков нет")
            self.assertEqual(got["kept"], [], "был сохранён — удалён")
            time.sleep(0.002)
            got = at.kept_ban({"wallet": v}, self.data)
            self.assertEqual([b["wallet"] for b in got["banned"]], [v, w], "новые — первыми")
            self.assertEqual(os.stat(os.path.join(self.data, "kept_banned.json")).st_mode & 0o777, 0o600)
            got = at.kept_unban({"wallet": w}, self.data)
            self.assertEqual(([b["wallet"] for b in got["banned"]], got["kept"]), ([v], []), "бан снят — не сохранён")
            self.assertIn(w, top(got), "бан снят — снова в отобранных")
            self.assertEqual(at.kept_unban({"wallet": w}, self.data)["banned"], got["banned"], "не в бане — без изменений")
            time.sleep(0.002)
            got = at.kept_add({"wallet": v}, self.data)
            self.assertEqual((got["banned"], [k["wallet"] for k in got["kept"]]), ([], [v]), "сохранил — бан снят")
            with mock.patch.object(at, "_write_json", side_effect=OSError(28, "нет места")):
                self.assertEqual(at.kept_ban({"wallet": w}, self.data), {"ok": False, "error": "no_write"})
            with open(os.path.join(self.data, "kept_banned.json"), "w", encoding="utf-8") as f:
                json.dump({w: 1}, f)
            with mock.patch.object(at, "_write_json", side_effect=OSError(28, "нет места")):
                self.assertEqual(at.kept_unban({"wallet": w}, self.data), {"ok": False, "error": "no_write"})

    def test_leaders_top_candidates_and_saved(self):
        """Отобранные во вкладку: кандидаты (до TOP_MAX) и сверх них сохранённые (до KEPT_MAX)."""
        row = {"trades": 5, "wins": 5, "pnl": 1.0, "hold_h": 1.0}
        n = at.TOP_MAX + at.KEPT_MAX
        got = at._leaders({"day": 1, "count": n + 5, "wallets": 9000,
                           "top": [{"wallet": f"0x{i:040x}", **row} for i in range(n + 5)]})
        self.assertEqual(len(got["top"]) if got else 0, n)

    def test_kept_all_saved_shown(self):
        """Служба сохранённых не ограничивает — во вкладке все (до KEPT_MAX), а не первые 200."""
        row = {"trades": 1, "wins": 1, "pnl": 1.0, "accounts": 1, "since": 100}
        with open(os.path.join(self.data, "kept.json"), "w", encoding="utf-8") as f:
            json.dump({"at": 1000, "kept": [{"wallet": f"0x{i:040x}", **row} for i in range(at.KEPT_MAX + 5)]}, f)
        self.assertEqual(len(at.kept(self.data)), at.KEPT_MAX)

    def test_friend_key_only_to_a_live_service(self):
        """Служба не работает (или без ключа хранилища) — ключ не принимаем: во
        входящем он лежал бы открытым, пока её нет; ничего не записано."""
        key = self.KEY
        with mock.patch("sys.stdout", io.StringIO()):
            for ago, vault, why in ((at.SERVICE_BEAT_MS + 1, True, "service_down"), (0, False, "no_vault")):
                self.beat(ago, vault)
                self.assertEqual(at.account_add({"name": "Саша", **key}, self.data)["error"], why)
            os.remove(os.path.join(self.data, "service.json"))
            self.assertEqual(at.account_add({"name": "Саша", **key}, self.data)["error"], "service_down")
            with open(os.path.join(self.data, "service.json"), "w", encoding="utf-8") as f:
                f.write("[мусор")
            self.assertEqual(at.account_add({"name": "Саша", **key}, self.data)["error"], "service_down")
        self.beat(at.SERVICE_BEAT_MS - 5000)
        self.assertEqual(at.accounts(self.data), [], "отказ — ничего не записано")

    def test_friend_add_validation_and_inbox(self):
        """Имя и ключ — проверка; ключ — во входящий файл службы (600), в список
        и журнал — без ключа; новый — остановлен; ключ — три строки латиницей
        без пробелов, до 128."""
        key = self.KEY
        with mock.patch("sys.stdout", io.StringIO()):
            for bad in ({**key, "name": ""}, {**key, "name": "x" * 41}, {**key, "name": 5}, {"name": "Саша"},
                        {"name": "Саша", **key, "secret": "s k"}, {"name": "Саша", **key, "key": "к"},
                        {"name": "Саша", **key, "passphrase": "p" * 129}, {"name": "Саша", **key, "key": " ak"}):
                got = at.account_add(bad, self.data)
                self.assertEqual(got["ok"], False, bad)
                self.assertIn(got["error"], ("bad_name", "bad_key"), bad)
        out = io.StringIO()
        a, home = self.add_friend(out)
        self.assertRegex(a["id"], r"^[0-9a-f]{8}$")
        self.assertEqual({k: a[k] for k in ("name", "on", "alive", "equity", "opens", "error")},
                         {"name": "Саша", "on": False, "alive": False, "equity": None, "opens": 0, "error": ""})
        inbox = os.path.join(home, "key.inbox")
        self.assertEqual(os.stat(inbox).st_mode & 0o777, 0o600)
        with open(inbox, encoding="utf-8") as f:
            self.assertEqual(json.load(f), key)
        with open(os.path.join(self.data, "accounts.json"), encoding="utf-8") as f:
            self.assertNotIn("sk", json.dumps(json.load(f)).replace("Саша", ""))
        self.assertNotIn("pp", out.getvalue())

    def test_friend_key_switch_and_brief(self):
        """Новый ключ — во входящий (служба жива, хранилище есть); «Старт»/«Стоп»
        — его switch.json; кратко о счёте — капитал, позиции, итог сделок."""
        a, home = self.add_friend()
        inbox = os.path.join(home, "key.inbox")
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(at.account_key({"id": "ffffffff", **self.KEY}, self.data)["error"], "not_found")
            self.assertEqual(at.account_key({"id": a["id"], "key": "x"}, self.data)["error"], "bad_key")
            self.beat(vault=False)
            self.assertEqual(at.account_key({"id": a["id"], **self.KEY}, self.data)["error"], "no_vault")
            self.beat()
            os.remove(inbox)
            self.assertTrue(at.account_key({"id": a["id"], **self.KEY, "key": "ak2"}, self.data)["ok"])
            with open(inbox, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["key"], "ak2")
            self.assertEqual(at.account_switch({"id": "../x"}, True, self.data)["error"], "not_found")
            self.assertTrue(at.account_switch({"id": a["id"]}, True, self.data)["accounts"][0]["on"])
            self.assertTrue(at.is_on(home))
        os.makedirs(os.path.join(home, "live"), exist_ok=True)
        with open(os.path.join(home, "live", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "equity": 512.5, "simulated": True, "error": "",
                       "opens": [{"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "opened": 1, "px": 1.0,
                                  "size": 1.0, "notional": 1.0}]}, f)
        with open(os.path.join(home, "live", "trades.jsonl"), "w", encoding="utf-8") as f:
            f.write('{"pnl": 12.5}\n{мусор\n{"pnl": "x"}\n[1]\n{"pnl": -2.25}\n')
        got = at.accounts(self.data)[0]
        self.assertEqual((got["equity"], got["opens"], got["simulated"], got["trades"], got["net"]),
                         (512.5, 1, True, 2, 10.25), "итог — сумма годных сделок, мусор — мимо")

    def test_friend_key_and_remove_never_race(self):
        """Новый ключ и «Старт»/«Стоп» — под замком списка: удаление друга
        между проверкой и записью оставило бы открытый ключ во входящем
        удалённого счёта (служба его уже не читает и не стирает)."""
        import threading  # noqa: PLC0415 — только этому тесту
        a, home = self.add_friend()
        os.remove(os.path.join(home, "key.inbox"))
        got: dict = {}
        with at._reg_lock(self.data):   # удаление «держит» список
            t = threading.Thread(target=lambda: got.update(r=at.account_key({"id": a["id"], **self.KEY}, self.data)))
            u = threading.Thread(target=lambda: got.update(s=at.account_switch({"id": a["id"]}, True, self.data)))
            with mock.patch("sys.stdout", io.StringIO()):
                t.start()
                u.start()
                t.join(0.3)
                self.assertTrue(t.is_alive(), "ждёт замка списка")
                at._save_registry(self.data, [])
                import shutil  # noqa: PLC0415
                shutil.rmtree(home)
        t.join(5)
        u.join(5)
        self.assertEqual((got["r"]["error"], got["s"]["error"]), ("not_found", "not_found"))
        self.assertFalse(os.path.exists(home), "ни ключа, ни каталога удалённого счёта")

    def test_friend_trades_summary_cached_until_file_changes(self):
        """Итог сделок друга — из памяти, пока trades.jsonl не менялся (500
        счетов × вся история на каждый показ вкладки — не читаем заново)."""
        _a, home = self.add_friend()
        os.makedirs(os.path.join(home, "live"))
        with open(os.path.join(home, "live", "state.json"), "w", encoding="utf-8") as f:
            json.dump({"heartbeat": 1, "opens": []}, f)
        path = os.path.join(home, "live", "trades.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"pnl": 1.5}\n')
        self.assertEqual(at.accounts(self.data)[0]["net"], 1.5)
        with mock.patch("builtins.open", wraps=open) as opened:
            self.assertEqual(at.accounts(self.data)[0]["trades"], 1)
        self.assertNotIn(path, [c.args[0] for c in opened.call_args_list], "не менялся — не читали заново")
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"pnl": 2}\n')
        self.assertEqual((at.accounts(self.data)[0]["trades"], at.accounts(self.data)[0]["net"]), (2, 3.5),
                         "дописан — заново")
        os.remove(path)
        self.assertEqual(at.accounts(self.data)[0]["trades"], 0)

    def test_friend_remove_only_stopped_and_empty(self):
        """Удалить — только остановленного, без позиций бота и без идущего входа;
        ключ стирается вместе с каталогом счёта."""
        a, home = self.add_friend()
        os.makedirs(os.path.join(home, "live"), exist_ok=True)
        state = os.path.join(home, "live", "state.json")
        with mock.patch("sys.stdout", io.StringIO()):
            at.account_switch({"id": a["id"]}, True, self.data)
            self.assertEqual(at.account_remove({"id": a["id"]}, self.data)["error"], "busy", "включён — нет")
            at.account_switch({"id": a["id"]}, False, self.data)
            for st, why in (({"heartbeat": 1, "opens": [{"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "opened": 1,
                                                         "px": 1.0, "size": 1.0, "notional": 1.0}]}, "с позицией — нет"),
                            ({"heartbeat": 1, "opens": [], "entering": {"inst": "BTC-USDT-SWAP"}}, "вход идёт — нет")):
                with open(state, "w", encoding="utf-8") as f:
                    json.dump(st, f)
                self.assertEqual(at.account_remove({"id": a["id"]}, self.data)["error"], "busy", why)
            os.remove(state)
            deal = json.dumps({"wallet": "0x" + "a" * 40, "pnl": 1.0, "opened": 5}) + "\n"
            with open(os.path.join(home, "live", "trades.jsonl"), "w", encoding="utf-8") as f:
                f.write(deal)
            self.assertEqual(at.account_remove({"id": a["id"]}, self.data)["accounts"], [])
            self.assertFalse(os.path.exists(home), "ключ стёрт вместе с каталогом счёта")
            hist = os.path.join(self.data, at.KEPT_HISTORY)
            names = os.listdir(hist)
            self.assertEqual(len(names), 1)
            self.assertRegex(names[0], "^" + a["id"] + r"-\d{13}\.jsonl$", "сделки — в историю (сохранённые трейдеры остаются)")
            with open(os.path.join(hist, names[0]), encoding="utf-8") as f:
                self.assertEqual(f.read(), deal)
            self.assertEqual(oct(os.stat(hist).st_mode & 0o777), "0o700")
            self.assertEqual(at.account_remove({"id": a["id"]}, self.data)["error"], "not_found")

    def test_friends_limit_switch_all_and_registry_guard(self):
        """Не больше 500; «Старт всем»/«Стоп всем» — только друзьям (свой счёт —
        своей кнопкой); список — только годные id (не путь), имя — до 40."""
        with mock.patch("sys.stdout", io.StringIO()):
            for i in range(at.ACCOUNTS_MAX):
                self.assertTrue(at.account_add({"name": f"n{i}", **self.KEY}, self.data)["ok"])
            self.assertEqual(at.account_add({"name": "лишний", **self.KEY}, self.data)["error"], "too_many")
            self.assertEqual(at.ACCOUNTS_MAX, 500)
            got = at.account_switch_all(True, self.data)["accounts"]
            self.assertEqual((len(got), all(a["on"] for a in got)), (500, True), "«Старт всем»")
            self.assertTrue(at.is_on(self.data), "свой счёт — своей кнопкой (не тронут)")
            at.stop_cmd(self.data)
            self.assertFalse(any(a["on"] for a in at.account_switch_all(False, self.data)["accounts"]))
            self.assertFalse(at.is_on(self.data))
        with open(os.path.join(self.data, "accounts.json"), "w", encoding="utf-8") as f:
            f.write("{мусор")
        self.assertEqual(at.accounts(self.data), [])
        with open(os.path.join(self.data, "accounts.json"), "w", encoding="utf-8") as f:
            json.dump({"accounts": [{"id": "../../etc"}, {"id": "ABCDEF12"}, "x", {"id": "0a1b2c3d", "name": "n" * 50}]}, f)
        self.assertEqual([(r["id"], len(r["name"])) for r in at.accounts(self.data)], [("0a1b2c3d", 40)])


    def test_unwritable_dir_is_a_reason_not_a_crash(self):
        # На сервере у whale-api домашний каталог только на чтение: кнопка
        # должна получить причину, а не 500 («нет связи» в приложении).
        out = io.StringIO()
        with mock.patch.object(at, "_set_on", side_effect=PermissionError(13, "Read-only file system")), \
                mock.patch("sys.stdout", out):
            for got in (at.start_cmd(self.data), at.stop_cmd(self.data)):
                self.assertEqual((got["ok"], got["error"]), (False, "no_write"))
        self.assertIn("[AUTO] старт: не записать", out.getvalue())
        with mock.patch.object(at, "_write_inbox", side_effect=PermissionError(13, "Read-only file system")), \
                mock.patch("sys.stdout", out):
            got = at.account_add({"name": "Саша", "key": "a", "secret": "b", "passphrase": "c"}, self.data)
        self.assertEqual((got["ok"], got["error"], at.accounts(self.data)), (False, "no_write", []))

    def test_default_dir_is_next_to_api_not_home(self):
        # whale-api может писать только в ReadWritePaths — каталог API среди них.
        self.assertTrue(os.environ.get("WT_AUTOTRADE_DIR") or at.DATA_DIR.startswith(ROOT + os.sep))
        with open(os.path.join(ROOT, "whale-api.service"), encoding="utf-8") as f:
            unit = f.read()
        rw = next(ln for ln in unit.splitlines() if ln.startswith("ReadWritePaths="))
        self.assertIn("/WalletTracker", rw)



class TraderDetailTest(unittest.TestCase):
    """Разворот трейдера: из отбора, снимок опроса, профиль Hyperliquid раз в сутки,
    сохранённый ли, наши сделки с ним — по договору с вкладкой, мусор — без него."""

    W = "0x" + "c" * 40

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = self.tmp.name
        os.makedirs(os.path.join(self.data, "live"))

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, obj):
        with open(os.path.join(self.data, name), "w", encoding="utf-8") as f:
            f.write(obj if isinstance(obj, str) else json.dumps(obj))

    def test_everything_about_the_trader(self):
        card = {"wallet": self.W, "trades": 10, "wins": 10, "pnl": 50.0, "hold_h": 1.5, "first": 1, "days": 10,
                "entries": 10, "liq": 0, "plus": 50.0, "minus": 0.0, "deps": 0, "acct": 200.0, "roi": 25.0}
        self.put("live/state.json", {"leaders": {"top": [card, "мусор"]},
                                     "hl_snap": {self.W: {"at": 5, "acct": 20000.0,
                                                          "pos": [["BTC", 0.5, 1e5, 10.0, 5000.0, False, 12.5, 91000.0, 5e4],
                                                                  ["мусор"]]}}})
        prof = {"at": 7, "perp": {"main": {"acct": 1.0, "ntl": 2.0, "margin": 3.0, "withdrawable": 4.0,
                                           "pos": [["BTC", 0.5, 1e5, 5e4, 125.5, 2.5, 91000.0, False, 10.0, 5000.0, -3.5]]},
                                  "xyz": None, "evil": {}},
                "spot": [["HYPE", 10.0, 1.0, 300.0], [1, 2], ["ETH", "10", 1.0, 3.0]], "portfolio": {"day": {"acct": 110.0, "pnl": 10.0, "vlm": 5.0},
                                                                         "не имя!": {}},
                "fills": {"n": 3, "from": 1, "to": 3, "closes": 2, "wins": 1, "win_pct": 50.0, "pnl": 50.0, "plus": 100.0, "minus": 50.0, "fees": 5.0,
                          "volume": 1.0, "liq": 1, "coins": [["BTC", 2, 100.0]]},
                "orders": [["BTC", "sell", 0.5, 9e4, 90500.0, "Stop Market", True], ["BTC", "вверх", 1, 1, 1, "x", True]],
                "stake": {"delegated": 12.5, "x": "мусор"}}
        self.put("profiles.json", {"traders": {self.W: prof}})
        with open(os.path.join(self.data, "live", "trades.jsonl"), "w", encoding="utf-8") as f:
            for i, pnl in enumerate((3.0, -1.0)):
                f.write(json.dumps({"coin": "BTC", "inst": "BTC-USDT-SWAP", "side": 1, "why": "трейдер вышел", "opened": i,
                                    "closed": i + 1, "px_in": 1.0, "px_out": 1.0, "pnl": pnl, "wallet": self.W}) + "\n")
        got = at.trader_detail(self.W, self.data, now=10)
        self.assertEqual(got["card"], {k: v for k, v in card.items() if k != "wallet"})
        self.assertEqual(got["now"], {"at": 5, "acct": 20000.0, "pos": [["BTC", 0.5, 1e5, 10.0, 5000.0, False, 12.5, 91000.0, 5e4]]})
        p = got["profile"]
        self.assertEqual(sorted(p["perp"]), ["main"], "xyz без ответа и чужая площадка — без них")
        self.assertEqual((p["spot"], list(p["portfolio"]), p["orders"], p["stake"]),
                         ([["HYPE", 10.0, 1.0, 300.0]], ["day"], [["BTC", "sell", 0.5, 9e4, 90500.0, "Stop Market", True]],
                          {"delegated": 12.5}))
        self.assertEqual((p["fills"]["win_pct"], p["fills"]["coins"]), (50.0, [["BTC", 2.0, 100.0]]))
        self.assertEqual((p["fills"]["plus"], p["fills"]["minus"]), (100.0, 50.0), "плюсы и минусы фьючерсов (профит-фактор)")
        self.assertNotIn("first", p, "первой фьючерсной сделки нет — без поля")
        self.put("profiles.json", {"traders": {self.W: {**prof, "first": 1_700_000_000_000}}})
        self.assertEqual(at.trader_detail(self.W, self.data, now=10)["profile"]["first"], 1_700_000_000_000)
        self.assertEqual((got["ours"], len(got["trades"]), got["kept"]), ({"trades": 2, "wins": 1, "net": 2.0}, 2, None))

    def test_not_found_and_garbage(self):
        self.put("profiles.json", {"traders": {"0xнет": {"at": 1}}})
        self.assertEqual(at.trader_detail("0xнет", self.data), {"ok": False, "error": "not_found"}, "не адрес — не ищем")
        self.assertEqual(at.trader_detail(self.W, self.data), {"ok": False, "error": "not_found"}, "ничего о нём нет")
        self.put("live/state.json", "[испорчен")
        self.put("profiles.json", {"traders": {self.W: {"at": "вчера"}}})
        self.assertEqual(at.trader_detail(self.W, self.data)["ok"], False, "испорченный профиль — как нет")
        self.put("profiles.json", {"traders": {self.W: {"at": 1, "perp": "x", "portfolio": [], "fills": 5}}})
        got = at.trader_detail(self.W, self.data)
        self.assertEqual(got["profile"], {"at": 1, "perp": {}, "spot": [], "portfolio": {}, "fills": {"coins": []},
                                          "orders": [], "stake": {}})
        self.assertEqual((got["card"], got["now"]), (None, None))
        self.put("live/state.json", {"leaders": "x", "hl_snap": {self.W: {"at": "x"}}})
        self.assertIsNone(at.trader_detail(self.W, self.data)["now"])
        self.put("kept.json", {"at": 1, "kept": [{"wallet": self.W, "trades": 4, "wins": 4, "pnl": 9.0, "accounts": 1, "since": 1}]})
        self.put("profiles.json", "[")
        self.assertEqual(at.trader_detail(self.W, self.data)["kept"]["trades"], 4, "сохранённый — уже есть что показать")


class KeptOrderContractTest(unittest.TestCase):
    """Номер сохранённого (#1, #2…) — ровно как у службы: она слушает по
    WebSocket первых 10 по этому номеру (правило владельца 15.12.2026).
    Общие случаи — тот же файл, что у WhaleScanner (kept_order в службе)."""

    def test_order_matches_service(self):
        with open(os.path.join(ROOT, "tests", "fixtures", "kept_order_cases.json"), encoding="utf-8") as f:
            cases = json.load(f)
        self.assertGreaterEqual(len(cases), 5)
        for c in cases:
            rows = []
            for r in sorted(c["rows"], key=lambda r: -r["pnl"]):
                st = at._perp_stats(c["profiles"].get(r["wallet"]), c["hist"].get(r["wallet"]))
                rows.append({"wallet": r["wallet"], **({"perp": st} if st is not None else {})})
            self.assertEqual([r["wallet"] for r in at._rate(rows)], c["order"], c["name"])


if __name__ == "__main__":
    unittest.main()
