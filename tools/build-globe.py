"""Контуры стран для макро-глобуса: python3 tools/build-globe.py <countries-110m.json>

Источник — Natural Earth, Admin 0 countries 1:110m (общественное достояние),
в TopoJSON-упаковке world-atlas 2.0.2 (© Michael Bostock, лицензия ISC):
npm pack world-atlas@2.0.2 и путь к countries-110m.json из архива.

Пишет src/assets/globe.json — свой компактный вид, без библиотек в
приложении: {"v": 1, "c": [{"id": "USA" | "", "r": [[x0, y0, x1, y1, …], …]}]},
координаты — долгота и широта в десятых долях градуса (целые числа). id —
код ISO 3166-1 alpha-3 только у стран, по которым есть данные ОЭСР (ISO_N3);
остальные страны рисуются серыми и id не нужен. Повторный запуск на том же
файле даёт тот же результат (тест tests/test_macro_policy.py это проверяет).
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "src", "assets", "globe.json")

# ISO 3166-1: числовой код (так страны названы в world-atlas) → alpha-3.
ISO_N3 = {
    "840": "USA", "124": "CAN", "484": "MEX", "076": "BRA", "032": "ARG", "152": "CHL", "170": "COL", "188": "CRI",
    "826": "GBR", "372": "IRL", "250": "FRA", "276": "DEU", "380": "ITA", "724": "ESP", "620": "PRT", "528": "NLD",
    "056": "BEL", "442": "LUX", "756": "CHE", "040": "AUT", "208": "DNK", "578": "NOR", "752": "SWE", "246": "FIN",
    "352": "ISL", "616": "POL", "203": "CZE", "703": "SVK", "348": "HUN", "705": "SVN", "191": "HRV", "642": "ROU",
    "100": "BGR", "300": "GRC", "792": "TUR", "233": "EST", "428": "LVA", "440": "LTU", "376": "ISR", "682": "SAU",
    "710": "ZAF", "356": "IND", "156": "CHN", "392": "JPN", "410": "KOR", "360": "IDN", "036": "AUS", "554": "NZL",
}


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


def build(topo: dict) -> dict:
    arcs = arcs_of(topo)
    out = []
    for g in topo["objects"]["countries"]["geometries"]:
        polys = g.get("arcs") or []
        if g.get("type") == "Polygon":
            polys = [polys]
        rings = [r for poly in polys for r in (ring(arcs, idx) for idx in poly) if len(r) >= 6]
        if rings:
            out.append({"id": ISO_N3.get(str(g.get("id", "")), ""), "r": rings})
    out.sort(key=lambda c: (c["id"] == "", c["id"]))
    return {"v": 1, "c": out}


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        data = build(json.load(f))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
        f.write("\n")
    ids = {c["id"] for c in data["c"]} - {""}
    print(f"{len(data['c'])} стран, с данными ОЭСР — {len(ids)}; нет контура: {sorted(set(ISO_N3.values()) - ids)}")


if __name__ == "__main__":
    main()
