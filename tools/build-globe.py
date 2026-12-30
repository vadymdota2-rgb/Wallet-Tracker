"""Контуры стран и коды стран для макро-глобуса:
python3 tools/build-globe.py <countries-110m.json> <codes.json>

Контуры — Natural Earth, Admin 0 countries 1:110m (общественное достояние),
в TopoJSON-упаковке world-atlas 2.0.2 (© Michael Bostock, лицензия ISC):
npm pack world-atlas@2.0.2 и путь к countries-110m.json из архива. Коды
стран ISO 3166-1 (alpha-2, alpha-3, числовой — общеизвестные факты) — из
codes.json пакета i18n-iso-countries 7.14.0 (лицензия MIT): npm pack
i18n-iso-countries@7.14.0. Косово кода ISO не имеет — у Евростата и
Всемирного банка оно XK / XKX, так и пишем.

Пишет:
  - src/assets/globe.json — свой компактный вид, без библиотек в приложении:
    {"v": 1, "l": пометка ISC, "c": [{"id": "USA" | "", "r": [[x0, y0, x1, y1, …], …]}]},
    координаты — долгота и широта в десятых долях градуса (целые числа);
  - таблицу alpha-3 → alpha-2 в src/lib/macro.ts и в wt_macro.py (между
    метками «ISO — сгенерировано tools/build-globe.py»): по ней сервер
    принимает только настоящие страны (не агрегаты вроде EAP или EU27), а
    приложение называет страну на языке человека.
Повторный запуск на тех же файлах даёт тот же результат.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "src", "assets", "globe.json")
TS = os.path.join(ROOT, "src", "lib", "macro.ts")
PY = os.path.join(ROOT, "wt_macro.py")
BEGIN = "ISO — сгенерировано tools/build-globe.py"
END = "конец ISO"
NOTICE = ("Country outlines: Natural Earth (public domain), via world-atlas 2.0.2. "
          "Copyright 2013-2019 Michael Bostock. Permission to use, copy, modify, and/or distribute this "
          "software for any purpose with or without fee is hereby granted, provided that the above copyright "
          "notice and this permission notice appear in all copies. THE SOFTWARE IS PROVIDED \"AS IS\" AND "
          "THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES "
          "OF MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT, "
          "INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR "
          "PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR "
          "IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.")
# Нет числового кода ISO: страна по имени в world-atlas → (alpha-3, alpha-2).
BY_NAME = {"Kosovo": ("XKX", "XK")}


def arcs_of(topo: dict) -> list[list[tuple[float, float]]]:
    """Дуги TopoJSON: квантованные и дельта-кодированные → градусы."""
    (sx, sy), (tx, ty) = topo["transform"]["scale"], topo["transform"]["translate"]
    out = []
    for arc in topo["arcs"]:
        x = y = 0
        pts = []
        for dx, dy in arc:
            x += dx
            y += dy
            pts.append((x * sx + tx, y * sy + ty))
        out.append(pts)
    return out


def ring(arcs: list[list[tuple[float, float]]], idx: list[int]) -> list[int]:
    """Кольцо из дуг (отрицательный номер — дуга задом наперёд; общая точка
    соседних дуг — один раз) → [x0, y0, x1, y1, …] в десятых градуса."""
    pts: list[tuple[float, float]] = []
    for i in idx:
        a = arcs[i] if i >= 0 else arcs[~i][::-1]
        pts.extend(a[1:] if pts else a)
    flat: list[int] = []
    for lon, lat in pts:
        x, y = round(lon * 10), round(lat * 10)
        if len(flat) >= 2 and flat[-2] == x and flat[-1] == y:
            continue
        flat += [x, y]
    return flat


def build(topo: dict, n3: dict[str, str]) -> dict:
    arcs = arcs_of(topo)
    out = []
    for g in topo["objects"]["countries"]["geometries"]:
        polys = g.get("arcs") or []
        if g.get("type") == "Polygon":
            polys = [polys]
        rings = [r for poly in polys for r in (ring(arcs, idx) for idx in poly) if len(r) >= 6]
        named = BY_NAME.get((g.get("properties") or {}).get("name", ""), ("", ""))[0]
        if rings:
            out.append({"id": n3.get(str(g.get("id", "")), named), "r": rings})
    out.sort(key=lambda c: (c["id"] == "", c["id"]))
    # Пометка ISC world-atlas едет вместе с контурами — в самом приложении,
    # а не только в LICENSE репозитория (лицензия: «in all copies»).
    return {"v": 1, "l": NOTICE, "c": out}


def iso_table(codes: list[list[str]]) -> dict[str, str]:
    # Косово у i18n-iso-countries — XK/XKK, у Евростата и Всемирного банка —
    # XK/XKX: одна страна — один код (BY_NAME), второго в таблице нет.
    named = {a2 for _, a2 in BY_NAME.values()}
    table = {a3: a2 for a2, a3, *_ in codes if a2 not in named}
    table.update(dict(BY_NAME.values()))
    return dict(sorted(table.items()))


def splice(path: str, body: str) -> None:
    """Заменить текст между метками BEGIN и END (сами метки — в комментариях)."""
    with open(path, encoding="utf-8") as f:
        src = f.read()
    pat = re.compile(rf"(.*{re.escape(BEGIN)}[^\n]*\n)(.*?)(\n[^\n]*{re.escape(END)})", re.S)
    new, n = pat.subn(lambda m: m.group(1) + body + m.group(3), src)
    if n != 1:
        sys.exit(f"{path}: метки ISO не найдены")
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)


def chunks(items: list[str], width: int) -> list[str]:
    lines, cur = [], ""
    for it in items:
        if cur and len(cur) + len(it) + 1 > width:
            lines.append(cur.rstrip())
            cur = ""
        cur += it + " "
    return [*lines, cur.rstrip()] if cur else lines


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        topo = json.load(f)
    with open(sys.argv[2], encoding="utf-8") as f:
        codes = json.load(f)
    n3 = {c[2]: c[1] for c in codes}
    data = build(topo, n3)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
        f.write("\n")
    table = iso_table(codes)
    pairs = [f"{a3}{a2}" for a3, a2 in table.items()]
    ts = "\n".join(f'  "{line} " +' for line in chunks(pairs, 100))
    splice(TS, f"const ISO_PAIRS =\n{ts.rstrip(' +')};")
    py = "\n".join(f'    "{line} "' for line in chunks(pairs, 100))
    splice(PY, f"ISO_PAIRS = (\n{py}\n)")
    ids = {c["id"] for c in data["c"]} - {""}
    print(f"{len(data['c'])} контуров, с кодом — {len(ids)}; кодов ISO — {len(table)}")


if __name__ == "__main__":
    main()
