"""Import the units list (цехлар.xls exported from 1C) into backend/app/seed_data/units.json.

Usage: python backend/tools_import_units.py "path/to/цехлар.xls"
"""
import json
import re
import sys
from pathlib import Path

import xlrd


def classify(name: str) -> str:
    n = name.lower().strip()
    if re.match(r"^ст\.?\s", n) or "разъезд" in n:
        return "station"
    if n.startswith("склад"):
        return "warehouse"
    if n.startswith("ржу") or "отдел" in n or n.startswith("спец"):
        return "department"
    return "facility"


def clean_station(name: str) -> str:
    return re.sub(r"^(ст|Ст)\.?\s+", "", name).strip()


def main(path: str) -> None:
    sh = xlrd.open_workbook(path).sheet_by_index(0)
    units = []
    for r in range(1, sh.nrows):
        row = [str(sh.cell_value(r, c)).strip() for c in range(sh.ncols)]
        # Columns: Основной | Наименование ("ORG | Name") | Код | Тип склада | Тип цен | Комментарий
        raw_name, code = row[1], row[2]
        if not raw_name or not code:
            continue
        if "|" in raw_name:
            org, name = [x.strip() for x in raw_name.split("|", 1)]
        else:
            org, name = None, raw_name
        name = re.sub(r"\s+", " ", name).strip()
        kind = classify(name)
        units.append({
            "code": code,
            "name": name,
            "short_name": clean_station(name) if kind == "station" else name,
            "kind": kind,
            "org_label": org,
            "price_type": row[4] or None,
            "comment": row[5] or None,
        })
    out = Path(__file__).parent / "app" / "seed_data" / "units.json"
    out.write_text(json.dumps(units, ensure_ascii=False, indent=1), encoding="utf-8")
    from collections import Counter
    print(len(units), "units ->", out, dict(Counter(u["kind"] for u in units)))


if __name__ == "__main__":
    main(sys.argv[1])
