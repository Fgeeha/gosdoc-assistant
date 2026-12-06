"""Пример: проверка документа и актуализация ИИ на запущенной системе.

    uv run python examples/docs-check/demo.py build            # пересобрать пример-положение.docx
    GOSDOC_PASSWORD=… uv run python examples/docs-check/demo.py run --url https://… --login …
    GOSDOC_PASSWORD=… uv run python examples/docs-check/demo.py run --training-npa   # локально

Документ ссылается на 59-ФЗ, 152-ФЗ и 24-ФЗ — они есть в нормативной базе после
tools/npa_seed.py. --training-npa загружает в организацию сокращённые учебные тексты
из tests/fixtures/npa: только для локального или тестового стенда, не для рабочего.
"""

import argparse
import logging
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("demo")
HERE = Path(__file__).resolve().parent
DOCUMENT = HERE / "пример-положение.docx"
TRAINING_NPA = HERE.parent.parent / "tests" / "fixtures" / "npa"

# Каждый абзац с ошибкой — отдельный случай; ожидаемый итог описан в README.md.
PARAGRAPHS = [
    "АДМИНИСТРАЦИЯ ГОРОДА ЭНСКА",
    "ПОЛОЖЕНИЕ",
    "о порядке рассмотрения обращений граждан в администрации города Энска",
    "1. Общие положения",
    # Устаревшая редакция закона.
    "1.1. Настоящее Положение разработано в соответствии с Федеральным законом от 02.05.2006 "
    "№ 59-ФЗ «О порядке рассмотрения обращений граждан Российской Федерации» "
    "(в ред. от 02.05.2006).",
    # Неверная дата закона.
    "1.2. Обработка персональных данных заявителей осуществляется в соответствии с Федеральным "
    "законом от 27.07.2007 № 152-ФЗ «О персональных данных».",
    # Закон утратил силу: правка требует выбора нового акта — модель не должна её выдумывать.
    "1.3. При рассмотрении обращений, содержащих сведения об информационных ресурсах, "
    "администрация руководствуется Федеральным законом от 20.02.1995 № 24-ФЗ "
    "«Об информации, информатизации и защите информации».",
    "2. Сроки рассмотрения",
    # Срок противоречит ч. 1 ст. 12 59-ФЗ.
    "2.1. Письменное обращение, поступившее в администрацию, рассматривается в течение 60 дней "
    "со дня его регистрации.",
    # Верный абзац: без замечаний и без правок.
    "2.2. В исключительных случаях глава администрации вправе продлить срок рассмотрения "
    "обращения не более чем на 30 дней, уведомив об этом заявителя.",
]


def build(_: argparse.Namespace) -> int:
    from docx import Document

    doc = Document()
    for text in PARAGRAPHS:
        doc.add_paragraph(text)
    doc.save(str(DOCUMENT))
    log.info("Собран %s", DOCUMENT)
    return 0


def _wait(fetch: Callable[[], dict[str, Any]], what: str, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        item = fetch()
        if item["status"] in ("done", "failed"):
            return item
        if time.monotonic() > deadline:
            raise TimeoutError(f"{what}: не дождались за {timeout} с")
        time.sleep(3)


def _training_npa(api: Any) -> None:
    names = ["59-fz-2006.docx", "59-fz-2024.docx", "152-fz.docx", "24-fz.html"]
    files = [("files", (n, (TRAINING_NPA / n).read_bytes())) for n in names]
    api.post("/api/npa/upload", files=files).raise_for_status()
    for act in api.get("/api/npa/acts").json():
        if act["number"] == "24-ФЗ" and act["organization_id"] and not act["repealed_at"]:
            note = "Утратил силу в связи с принятием Федерального закона от 27.07.2006 № 149-ФЗ"
            body = {"repealed_at": "2006-08-08", "repealed_note": note}
            api.patch(f"/api/npa/acts/{act['id']}", json=body).raise_for_status()
    log.info("Учебная нормативная база загружена в организацию")


def _marked(diff: list[dict[str, str]]) -> str:
    """Сравнение для терминала: [-удалено-] {+добавлено+}."""
    marks = {"equal": "{}", "delete": "[-{}-]", "insert": "{{+{}+}}"}
    return "".join(marks[o["op"]].format(o["text"]) for o in diff)


def _show(result: dict[str, Any]) -> None:
    for item in result["items"]:
        print(f"\nАбзац {item['paragraph'] + 1}: {_marked(item['diff'])}")
        for c in item["changes"]:
            print(f"  правка: {c['explanation']} — {c['norm']}")
    print(
        f"\nАбзацев с замечаниями: {result['paragraphs_total']}, правок: {len(result['items'])}, "
        f"без обоснованной правки: {result['dropped']}, сверх лимита: {result['skipped']}, "
        f"замечаний без найденного абзаца: {result['unmatched']}"
    )


def run(args: argparse.Namespace) -> int:
    import httpx

    password = os.environ.get("GOSDOC_PASSWORD")
    if not password:
        log.error("Задайте пароль в переменной окружения GOSDOC_PASSWORD")
        return 2
    with httpx.Client(base_url=args.url, timeout=300) as api:
        credentials = {"login": args.login, "password": password}
        api.post("/api/auth/login", json=credentials).raise_for_status()
        if args.training_npa:
            _training_npa(api)
        r = api.post("/api/files", files={"file": (DOCUMENT.name, DOCUMENT.read_bytes())})
        r.raise_for_status()
        jobs = api.post("/api/docs-check/jobs", json={"file_ids": [r.json()["id"]]})
        jobs.raise_for_status()
        job_id = jobs.json()[0]["id"]
        log.info("Проверка № %s запущена", job_id)

        def check() -> dict[str, Any]:
            listed: list[dict[str, Any]] = api.get("/api/docs-check/jobs").json()
            return next(j for j in listed if j["id"] == job_id)

        if (job := _wait(check, "проверка", args.timeout))["status"] == "failed":
            log.error("Проверка не удалась: %s", job["error"])
            return 1
        for f in api.get(f"/api/docs-check/jobs/{job_id}/report").json()["findings"]:
            print(f"[{f['severity']}] {f['message']} | {f['doc_fragment'][:70]}…")

        api.post(f"/api/docs-check/jobs/{job_id}/revise").raise_for_status()
        revision = _wait(
            lambda: api.get(f"/api/docs-check/jobs/{job_id}/revision").json(),
            "актуализация",
            args.timeout,
        )
        if revision["status"] == "failed":
            log.error("Актуализация не удалась: %s", revision["error"])
            return 1
        _show(revision["result"])
        print(f"\nОтчёт и сравнение: {args.url}/check/{job_id}")
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build", help="пересобрать пример-положение.docx")
    r = sub.add_parser("run", help="проверить пример и запустить актуализацию ИИ")
    r.add_argument("--url", default="http://localhost:8080")
    r.add_argument("--login", default="admin")
    r.add_argument("--timeout", type=int, default=1800, help="ожидание каждого шага, с")
    r.add_argument("--training-npa", action="store_true", help="загрузить учебные акты")
    args = parser.parse_args()
    return {"build": build, "run": run}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
