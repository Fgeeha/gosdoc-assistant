"""Реестр ГОСТов из открытых данных Росстандарта — в нормативную базу, без текстов.

Ссылка на ГОСТ в документе находит стандарт и сверяется с отменой. Росстандарт
публикует только действующие и принятые стандарты, без отменённых и без «взамен»,
поэтому отменённые и их замены берутся из списка tools/gost_replaced.csv.

    uv run python tools/gost_registry.py fetch                  # скачать CSV в var/gost-registry
    uv run python tools/gost_registry.py upload --dry-run       # что будет загружено
    GOSDOC_PASSWORD=… uv run python tools/gost_registry.py upload --url https://…
"""

import argparse
import csv
import json
import logging
import os
import re
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

log = logging.getLogger("gost_registry")

SITE = "https://www.rst.gov.ru"
DATASETS = ("7706406291-nationalstandards", "7706406291-interstatestandards")
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) Gecko/20100101 Firefox/128.0"
ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "var" / "gost-registry"
REPLACED_CSV = Path(__file__).with_name("gost_replaced.csv")
# Документация, ИТ, защита информации, оформление документов.
DEFAULT_OKS = "35.,01.140,01.110,01.040.35,01.040.01"
STATUSES = ("Действует", "Действует только в РФ", "Принят")
BATCH = 1000


def _get(url: str) -> bytes:
    # Адреса — только SITE из этого файла, не пользовательский ввод.
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
        data: bytes = response.read()
    return data


def fetch(args: argparse.Namespace) -> int:
    """Последний по дате файл каждого набора; перекодируется в UTF-8."""
    args.out.mkdir(parents=True, exist_ok=True)
    meta: dict[str, str] = {}
    for dataset in DATASETS:
        page = _get(f"{SITE}/opendata/{dataset}").decode("utf-8", "replace")
        files = re.findall(rf"/opendata/{dataset}/(data-(\d{{8}})-structure-\d+\.csv)", page)
        if not files:
            log.error("%s: на странице набора нет файла данных", dataset)
            return 1
        name, stamp = max(files, key=lambda f: f[1])
        text = _get(f"{SITE}/opendata/{dataset}/{name}").decode("cp1251")
        (args.out / f"{dataset}.csv").write_text(text, encoding="utf-8")
        meta[dataset] = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
        log.info("%s: %s, данные на %s", dataset, name, meta[dataset])
    (args.out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


def load_registry(out: Path) -> dict[str, dict[str, str]]:
    """Обозначение → строка набора (Обозначение, Заглавие…, Статус, Код ОКС)."""
    rows: dict[str, dict[str, str]] = {}
    for dataset in DATASETS:
        path = out / f"{dataset}.csv"
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f, delimiter=";"):
                designation = " ".join((row.get("Обозначение") or "").split())
                if designation.startswith("ГОСТ"):
                    rows[designation] = row
    return rows


def load_replaced(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def build_items(
    registry: dict[str, dict[str, str]], replaced: list[dict[str, str]], oks: list[str] | None
) -> list[dict[str, Any]]:
    """Отобранные по ОКС действующие стандарты, отменённые из списка и их замены."""

    def item(designation: str, title: str) -> dict[str, Any]:
        return {"kind": "gost", "number": designation, "title": title, "issuer": "Росстандарт"}

    items: dict[str, dict[str, Any]] = {}
    for designation, row in registry.items():
        codes = row.get("Код ОКС") or ""
        if row.get("Статус") not in STATUSES:
            continue
        if oks is None or any(c.strip().startswith(p) for c in codes.split(",") for p in oks):
            items[designation] = item(designation, row.get("Заглавие на русском языке") or "")
    for r in replaced:
        repealed = date.fromisoformat(r["repealed_at"])
        items[r["designation"]] = {
            **item(r["designation"], r["title"]),
            "repealed_at": repealed.isoformat(),
            "repealed_note": f"Заменён: {r['replaced_by']}.",
        }
        # Замена должна находиться, даже если её нет в отборе или в устаревшем реестре.
        for new in (s.strip() for s in r["replaced_by"].split(" и ")):
            if new not in items:
                title = (registry.get(new) or {}).get("Заглавие на русском языке") or ""
                items[new] = item(new, title)
    return list(items.values())


def upload(args: argparse.Namespace) -> int:
    registry = load_registry(args.out)
    oks = None if args.all else [p.strip() for p in args.oks.split(",") if p.strip()]
    items = build_items(registry, load_replaced(args.replaced), oks)
    repealed = sum(1 for i in items if i.get("repealed_at"))
    log.info(
        "В реестре %d ГОСТов; к загрузке %d, из них отменённых %d",
        len(registry),
        len(items),
        repealed,
    )
    if args.dry_run:
        return 0
    import httpx

    password = os.environ.get("GOSDOC_PASSWORD")
    if not password:
        log.error("Задайте пароль в переменной окружения GOSDOC_PASSWORD")
        return 2
    totals = {"created": 0, "updated": 0}
    skipped: list[str] = []
    with httpx.Client(base_url=args.url, timeout=300) as api:
        credentials = {"login": args.login, "password": password}
        api.post("/api/auth/login", json=credentials).raise_for_status()
        for start in range(0, len(items), BATCH):
            batch = items[start : start + BATCH]
            r = api.post("/api/npa/registry", json={"shared": True, "acts": batch})
            r.raise_for_status()
            result = r.json()
            totals["created"] += result["created"]
            totals["updated"] += result["updated"]
            skipped += result["skipped"]
            log.info("%d/%d", min(start + BATCH, len(items)), len(items))
    log.info("Создано %(created)d, обновлено %(updated)d", totals)
    if skipped:
        log.warning(
            "Пропущено %d (обозначение не распознаётся): %s",
            len(skipped),
            ", ".join(skipped[:20]),
        )
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch", help="скачать наборы данных Росстандарта")
    u = sub.add_parser("upload", help="загрузить отобранные ГОСТы в запущенную систему")
    u.add_argument("--url", default="http://localhost:8080")
    u.add_argument("--login", default="admin")
    u.add_argument("--oks", default=DEFAULT_OKS, help="префиксы кодов ОКС через запятую")
    u.add_argument("--all", action="store_true", help="весь реестр, без отбора по ОКС")
    u.add_argument("--replaced", type=Path, default=REPLACED_CSV, help="отменённые и замены")
    u.add_argument("--dry-run", action="store_true", help="только посчитать")
    args = parser.parse_args()
    return fetch(args) if args.cmd == "fetch" else upload(args)


if __name__ == "__main__":
    raise SystemExit(main())
