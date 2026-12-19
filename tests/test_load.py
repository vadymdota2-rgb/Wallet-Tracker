"""wt_load: строка нагрузки в журнал API — на поддельном /proc и на настоящем."""
import os
import shutil
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import wt_load as wl  # noqa: E402 — после sys.path


def stat(name: str, ut: int, st: int) -> str:
    # pid (comm) state ppid pgrp session tty tpgid flags minflt cminflt majflt cmajflt utime stime …
    return f"7 ({name}) S 1 7 7 0 -1 0 0 0 0 0 {ut} {st} 0 0 20 0 1 0 0 0 0\n"


class FakeProc:
    def __init__(self) -> None:
        self.dir = tempfile.mkdtemp()
        os.mkdir(f"{self.dir}/task")

    def set(self, total: int, threads: dict[int, int], status: str = "VmRSS:\t 204800 kB\nRssAnon:\t 102400 kB\n") -> None:
        with open(f"{self.dir}/stat", "w") as f:
            f.write(stat("python3", total, 0))
        for t in os.listdir(f"{self.dir}/task"):
            shutil.rmtree(f"{self.dir}/task/{t}")
        for tid, tk in threads.items():
            os.mkdir(f"{self.dir}/task/{tid}")
            with open(f"{self.dir}/task/{tid}/stat", "w") as f:
                f.write(stat("py thread) x", tk - tk // 3, tk // 3))
        with open(f"{self.dir}/status", "w") as f:
            f.write(status)

    def close(self) -> None:
        shutil.rmtree(self.dir)


class TicksTest(unittest.TestCase):
    def test_name_with_spaces_and_brackets(self):
        self.assertEqual(wl.ticks(stat("a) (b c)", 120, 30)), 150)

    def test_broken_line(self):
        for bad in ("", "7 (x) S 1", "7 (x) S 1 7 7 0 -1 0 0 0 0 0 u s"):
            with self.assertRaises((ValueError, IndexError)):
                wl.ticks(bad)

    def test_group(self):
        self.assertEqual(wl.group("Thread-12 (_liqs_loop)"), "_liqs_loop")
        self.assertEqual(wl.group("funding"), "funding")
        self.assertEqual(wl.group(""), "без имени")
        self.assertEqual(wl.group("x" * 99), "x" * 60)


class LineTest(unittest.TestCase):
    def setUp(self):
        self.p = FakeProc()

    def tearDown(self):
        self.p.close()

    def test_line_by_function(self):
        self.p.set(1000, {7: 100, 8: 200, 9: 300})
        a = wl.take(self.p.dir)
        self.assertIsNotNone(a)
        # Через час: поток 8 и 9 — одна функция, 10 — новый, 7 не тратил.
        # Процесс потратил 102 000 тактов, живые — 72 300 + 10 000: остальное
        # — потоки, закончившиеся за окно (запросы).
        self.p.set(103_000, {7: 100, 8: 36_200, 9: 36_600, 10: 10_000})
        b = wl.take(self.p.dir)
        self.assertIsNotNone(b)
        b.at = a.at + 3600
        names = {7: "MainThread", 8: "Thread-3 (_liqs_loop)", 9: "Thread-4 (_liqs_loop)", 10: "funding"}
        s = wl.line(a, b, names, 100.0, wl.memory(self.p.dir))
        self.assertTrue(s.startswith("[api] нагрузка за 60 мин: процессор 28 % ядра, потоков 4; "
                                     "память: RSS 200 МБ, своя (anon) 100 МБ; по функциям: "), s)
        self.assertIn("_liqs_loop×2 12,1 мин, funding 1,7 мин, завершившиеся (запросы) 3,3 мин", s)
        self.assertNotIn("MainThread", s)   # 0 тактов за окно — не в строке

    def test_tid_reused_counts_from_zero(self):
        a = wl.Sample({5: 9000}, 9000, 0.0)
        b = wl.Sample({5: 600}, 9600, 60.0)
        self.assertIn("worker 6 с", wl.line(a, b, {5: "worker"}, 100.0, None))

    def test_top_and_rest(self):
        a = wl.Sample({}, 0, 0.0)
        per = {i: (i + 1) * 6000 for i in range(wl.TOP + 2)}
        b = wl.Sample(per, sum(per.values()), 3600.0)
        s = wl.line(a, b, {i: f"f{i}" for i in per}, 100.0, None)
        self.assertIn(f"f{wl.TOP + 1} 10,0 мин", s)
        self.assertNotIn("f1 ", s)
        self.assertIn("прочие 3,0 мин", s)   # f0 1 мин + f1 2 мин
        self.assertNotIn("память", s)

    def test_nothing_spent(self):
        a = wl.Sample({1: 5}, 5, 0.0)
        self.assertTrue(wl.line(a, wl.Sample({1: 5}, 5, 60.0), {}, 100.0, None).endswith("по функциям: —"))

    def test_no_proc(self):
        self.assertIsNone(wl.take(self.p.dir + "/нет"))
        self.assertIsNone(wl.memory(self.p.dir + "/нет"))

    def test_memory_needs_both(self):
        self.p.set(1, {}, status="VmRSS:\t 1 kB\n")
        self.assertIsNone(wl.memory(self.p.dir))
        self.p.set(1, {}, status="VmRSS:\t x kB\nRssAnon:\t 2 kB\n")
        self.assertIsNone(wl.memory(self.p.dir))

    def test_vanished_thread_skipped(self):
        self.p.set(10, {3: 10})
        os.remove(f"{self.p.dir}/task/3/stat")
        os.mkdir(f"{self.p.dir}/task/self")
        got = wl.take(self.p.dir)
        self.assertIsNotNone(got)
        self.assertEqual(got.per, {})


class RunTest(unittest.TestCase):
    def test_hourly_lines_and_survives(self):
        p = FakeProc()
        p.set(0, {1: 0})
        logs: list[str] = []
        waits: list[float] = []
        step = iter([(6000, {1: 6000}), None, (12000, {1: 12000})])

        def sleep(sec: float) -> None:
            waits.append(sec)
            nxt = next(step, "stop")
            if nxt == "stop":
                raise StopIteration
            if nxt is None:
                shutil.rmtree(f"{p.dir}/task")   # /proc на миг не прочитался — пропуск
            else:
                os.makedirs(f"{p.dir}/task", exist_ok=True)
                p.set(*nxt)

        with self.assertRaises(StopIteration):
            wl.run(logs.append, sleep, p.dir)
        p.close()
        self.assertEqual(waits, [wl.FIRST_SEC, wl.EVERY_SEC, wl.EVERY_SEC, wl.EVERY_SEC])
        self.assertEqual(len(logs), 2)
        self.assertTrue(all(s.startswith("[api] нагрузка за ") for s in logs))

    def test_broken_line_is_logged_not_raised(self):
        p = FakeProc()
        p.set(0, {1: 0})
        logs: list[str] = []
        calls = iter([None])

        def sleep(_sec: float) -> None:
            if next(calls, "stop") == "stop":
                raise StopIteration

        orig = wl.line
        wl.line = lambda *_a: 1 / 0  # type: ignore[assignment,misc]
        try:
            with self.assertRaises(StopIteration):
                wl.run(logs.append, sleep, p.dir)
        finally:
            wl.line = orig
            p.close()
        self.assertEqual(logs, ["[api] нагрузка: сбой записи: ZeroDivisionError"])

    def test_no_proc_exits(self):
        wl.run(lambda _s: self.fail("строки быть не должно"), lambda _s: self.fail("ждать не должен"), "/нет/такого")

    def test_real_proc_and_named_thread(self):
        stop = threading.Event()
        t = threading.Thread(target=stop.wait, name="load-test")
        t.start()
        try:
            got = wl.take()
            names = wl.names_now()
        finally:
            stop.set()
            t.join()
        self.assertIsNotNone(got)
        self.assertIn(t.native_id, got.per)
        self.assertEqual(names[t.native_id], "load-test")
        self.assertIsNotNone(wl.memory())

    def test_start_runs_named_daemon(self):
        seen: list[threading.Thread] = []
        orig = threading.Thread.start

        def fake(self_t: threading.Thread) -> None:
            seen.append(self_t)

        threading.Thread.start = fake  # type: ignore[method-assign]
        try:
            wl.start()
        finally:
            threading.Thread.start = orig  # type: ignore[method-assign]
        self.assertEqual([(x.name, x.daemon) for x in seen], [("load-log", True)])

    def test_api_starts_it(self):
        with open(os.path.join(ROOT, "whale_api.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src.count("    wt_load.start()\n"), 1)


if __name__ == "__main__":
    unittest.main()
