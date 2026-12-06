"""Модуль 1: нормативная база (две редакции 59-ФЗ, 152-ФЗ, отменённый 24-ФЗ) и проверка документа."""

import io
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from gosdoc import cli
from gosdoc.core.config import get_settings
from gosdoc.core.queue import get_enqueue
from gosdoc.core.storage import get_storage
from gosdoc.docs_check.checker import check_ref
from gosdoc.docs_check.models import NpaAct
from gosdoc.docs_check.npa import PgTextIndex, SearchBackends, find_act
from gosdoc.docs_check.npa_refs import NpaRef, canonical_key
from gosdoc.docs_check.service import run_check_job, run_index_job, run_revise_job
from sqlalchemy.orm import Session, sessionmaker

from tests.conftest import MakeUser, login
from tests.npa_fakes import backends, checking_model

pytestmark = pytest.mark.integration
NPA = Path(__file__).parent.parent / "fixtures" / "npa"
EXAMPLE = Path(__file__).parents[2] / "examples" / "docs-check" / "пример-положение.docx"


@pytest.fixture
def prompts() -> list[str]:
    return []


@pytest.fixture
def systems() -> list[str]:
    return []


@pytest.fixture
def check_client(
    client: TestClient, sessions: sessionmaker[Session], prompts: list[str], systems: list[str]
) -> TestClient:
    app = client.app
    storage = app.dependency_overrides[get_storage]()  # type: ignore[attr-defined]
    search = backends(prompts, systems)

    def run_now(queue: str, actor: str, item_id: int) -> None:
        if actor == "index_npa_edition":
            run_index_job(sessions, storage, search, get_settings(), item_id)
        elif actor == "process_docs_revise":
            run_revise_job(sessions, storage, search.llm, get_settings(), item_id)
        else:
            assert actor == "process_docs_check"
            run_check_job(sessions, storage, search, get_settings(), item_id)

    app.dependency_overrides[get_enqueue] = lambda: run_now  # type: ignore[attr-defined]
    return client


def upload_npa(c: TestClient, names: list[str], **form: str) -> list[dict]:  # type: ignore[type-arg]
    files = [("files", (n, (NPA / n).read_bytes())) for n in names]
    r = c.post("/api/npa/upload", files=files, data=form)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def test_outdated_reference_found_with_quote(
    check_client: TestClient, make_user: MakeUser, prompts: list[str]
) -> None:
    c = check_client
    org = 1000 + len(
        prompts
    )  # своя организация: ведомственные акты не пересекаются с другими тестами
    admin = make_user(roles=["npa_admin", "user"], org_id=org)
    login(c, admin.login)
    loaded = upload_npa(c, ["59-fz-2006.docx", "59-fz-2024.docx", "152-fz.docx", "24-fz.html"])
    assert all(x["ok"] for x in loaded), loaded
    assert "новая редакция с 04.08.2023" in loaded[1]["message"]

    acts = {a["number"]: a for a in c.get("/api/npa/acts").json() if a["organization_id"] == org}
    fz59 = acts["59-ФЗ"]
    assert [e["effective_from"] for e in fz59["editions"]] == ["2006-05-02", "2023-08-04"]
    assert fz59["editions"][0]["effective_to"] == "2023-08-03"
    assert all(e["status"] == "indexed" for a in acts.values() for e in a["editions"])
    # Просмотр акта: текст редакции по фрагментам; чужая редакция под этим актом не отдаётся.
    edition_id = fz59["editions"][1]["id"]
    assert c.get(f"/api/npa/acts/{fz59['id']}").json()["label"] == fz59["label"]
    chunks = c.get(f"/api/npa/acts/{fz59['id']}/editions/{edition_id}/text").json()
    assert any(ch["path"].startswith("ст. 12") and ch["text"] for ch in chunks)
    other = c.get(f"/api/npa/acts/{acts['24-ФЗ']['id']}/editions/{edition_id}/text")
    assert other.status_code == 404
    r = c.patch(
        f"/api/npa/acts/{acts['24-ФЗ']['id']}",
        json={
            "repealed_at": "2006-08-08",
            "repealed_note": "Утратил силу в связи с принятием Федерального закона от 27.07.2006 № 149-ФЗ",
        },
    )
    assert r.status_code == 200, r.text
    changes = [
        x["change"]
        for x in c.get("/api/npa/changes").json()
        if x["act_id"] in {a["id"] for a in acts.values()}
    ]
    assert {"added", "new_edition", "repealed"} <= set(changes)

    login(c, (user := make_user(org_id=org)).login)
    assert c.post("/api/npa/upload", files=[("files", ("x.docx", b"x"))]).status_code == 403
    r = c.post(
        "/api/files", files={"file": ("порядок.docx", (NPA / "checked-document.docx").read_bytes())}
    )
    job = c.post("/api/docs-check/jobs", json={"file_ids": [r.json()["id"]]}).json()[0]
    report = c.get(f"/api/docs-check/jobs/{job['id']}/report")
    assert report.status_code == 200, c.get("/api/docs-check/jobs").json()
    data = report.json()
    # Имя документа отдаётся и в отчёте, и в списке проверок.
    assert data["input_name"] == "порядок.docx"
    assert c.get("/api/docs-check/jobs").json()[0]["input_name"] == "порядок.docx"

    repealed = next(
        f
        for f in data["findings"]
        if "утратившего силу" in f["message"] or "утративший силу" in f["message"]
    )
    assert repealed["severity"] == "critical" and "149-ФЗ" in repealed["quote"]
    outdated = [f for f in data["findings"] if "устаревшую редакцию" in f["message"]]
    assert outdated, data["findings"]
    art12 = next(f for f in outdated if "ст. 12 ч. 1" in f["norm"])
    assert "Текст ст. 12 ч. 1 изменился" in art12["message"]
    assert "в соответствии с их компетенцией" in art12["quote"]  # цитата действующей нормы

    content = [f for f in data["findings"] if f["kind"] == "content"]
    assert (
        len(content) == 1
        and content[0]["quote"] == "рассматривается в течение 30 дней со дня его регистрации"
    )
    assert "ст. 12 ч. 1" in content[0]["norm"] and "60 дней" in content[0]["doc_fragment"]
    assert data["summary"]["unverified_dropped"] == 1  # выдуманная цитата отброшена
    assert data["is_draft"] and data["summary"]["prompt_version"] == "docs-check-content-v1"
    assert not any(
        "152-ФЗ" in f["npa_ref"] for f in data["findings"]
    )  # актуальная ссылка без замечаний
    # В модель уходят только абзацы документа и тексты норм, а не весь документ разом.
    assert prompts and all("АДМИНИСТРАЦИЯ ГОРОДА ЭНСКА" not in p for p in prompts)

    doc = Document(io.BytesIO(c.get(f"/api/files/{data['result_docx_file_id']}/content").content))
    comments = list(doc.comments)
    assert len(comments) == len(data["findings"])
    assert any("Предлагаемая правка: Замените «60 дней» на «30 дней»" in cm.text for cm in comments)
    assert c.get(f"/api/files/{data['report_docx_file_id']}/content").status_code == 200

    finding = content[0]["id"]
    r = c.post(
        f"/api/docs-check/jobs/{job['id']}/findings/{finding}/verdict", json={"verdict": "accepted"}
    )
    assert r.status_code == 200 and r.json()["user_verdict"] == "accepted"

    login(c, make_user(org_id=org).login)  # чужой отчёт не виден
    assert c.get(f"/api/docs-check/jobs/{job['id']}/report").status_code == 404
    assert user.id != admin.id


def test_check_without_elasticsearch_and_vector_store(
    client: TestClient,
    sessions: sessionmaker[Session],
    make_user: MakeUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Без внешних индексов нормы ищутся в PostgreSQL, эмбеддинги не запрашиваются."""
    prompts: list[str] = []
    llm = checking_model(prompts, embeddings=False)
    search = SearchBackends(PgTextIndex(sessions), None, llm)
    storage = client.app.dependency_overrides[get_storage]()  # type: ignore[attr-defined]

    def run_now(queue: str, actor: str, item_id: int) -> None:
        run = run_index_job if actor == "index_npa_edition" else run_check_job
        run(sessions, storage, search, get_settings(), item_id)

    client.app.dependency_overrides[get_enqueue] = lambda: run_now  # type: ignore[attr-defined]
    org = 2000
    login(client, make_user(roles=["npa_admin", "user"], org_id=org).login)
    assert all(x["ok"] for x in upload_npa(client, ["59-fz-2006.docx", "59-fz-2024.docx"]))
    r = client.post(
        "/api/files", files={"file": ("порядок.docx", (NPA / "checked-document.docx").read_bytes())}
    )
    job = client.post("/api/docs-check/jobs", json={"file_ids": [r.json()["id"]]}).json()[0]
    report = client.get(f"/api/docs-check/jobs/{job['id']}/report")
    assert report.status_code == 200, client.get("/api/docs-check/jobs").json()
    content = [f for f in report.json()["findings"] if f["kind"] == "content"]
    assert [f["quote"] for f in content] == [
        "рассматривается в течение 30 дней со дня его регистрации"
    ]
    # Команда переиндексации (переход на Elasticsearch/Milvus и обратно): всё в очередь, ждёт итог.
    monkeypatch.setattr("gosdoc.cli.enqueue", run_now)
    cli.main(["reindex-npa", "--wait"])  # код возврата зависит от редакций других тестов
    acts = [a for a in client.get("/api/npa/acts").json() if a["organization_id"] == org]
    assert acts and all(e["status"] == "indexed" for a in acts for e in a["editions"])
    # Морфология: слова запроса в других формах, чем в тексте нормы.
    assert PgTextIndex(sessions).search("рассмотрение обращения", org, 5)
    # Чужой организации ведомственные акты не находятся.
    assert PgTextIndex(sessions).search("рассмотрение обращения в течение 30 дней", org, 5)
    assert not PgTextIndex(sessions).search("рассмотрение обращения в течение 30 дней", org + 1, 5)


def test_same_law_number_in_different_years(sessions: sessionmaker[Session]) -> None:
    """273-ФЗ 2008 года и 273-ФЗ 2012 года — разные акты; ссылка без даты неоднозначна."""
    from datetime import date

    with sessions.begin() as db:
        for adopted, number in (
            (date(2008, 12, 25), "273-ФЗ"),
            (date(2012, 12, 29), "273-ФЗ"),
            (date(2006, 5, 2), "59-ФЗ"),
        ):
            db.add(
                NpaAct(
                    organization_id=None,
                    kind="federal_law",
                    number=number,
                    adopted_at=adopted,
                    title="",
                    canonical_key=canonical_key("federal_law", number, adopted),
                )
            )
    with sessions() as db:
        found = find_act(db, 1, canonical_key("federal_law", "273-ФЗ", date(2012, 12, 29)))
        assert found is not None and found.adopted_at == date(2012, 12, 29)
        assert find_act(db, 1, canonical_key("federal_law", "273-ФЗ", None)) is None
        # Единственный закон с таким номером находится и без даты, и с неверным годом
        assert find_act(db, 1, canonical_key("federal_law", "59-ФЗ", None)) is not None
        assert find_act(db, 1, canonical_key("federal_law", "59-ФЗ", date(2007, 5, 2))) is not None
        # …но при другом годе сообщается только о дате: это может быть другой закон
        found.repealed_at = date(2020, 1, 1)
        ref = NpaRef("273-ФЗ", "federal_law", "273-ФЗ", date(2012, 12, 29), None, "5", None, 0)
        assert check_ref(db, 1, ref, ["текст"], date.today())[0].severity == "critical"
        db.delete(found)
        db.flush()
        (only,) = check_ref(db, 1, ref, ["текст"], date.today())
        assert only.severity == "warning" and "25.12.2008" in only.message


def test_gost_registry_without_text(client: TestClient, make_user: MakeUser) -> None:
    """Реестр ГОСТов: акты без редакций, отмена ставится, нераспознанное пропускается."""
    login(client, make_user(roles=["npa_admin", "user"], org_id=3000).login)
    acts = [
        {"kind": "gost", "number": "ГОСТ Р 34.11-2012", "title": "Функция хэширования"},
        {
            "kind": "gost",
            "number": "Р 34.11–94",
            "repealed_at": "2013-01-01",
            "repealed_note": "Заменён: ГОСТ Р 34.11-2012.",
        },
        {"kind": "gost", "number": "ГОСТ Р ИСО/МЭК МФС 10607-1-94"},
        {"kind": "unknown", "number": "1"},
    ]
    assert client.post("/api/npa/registry", json={"shared": True, "acts": acts}).status_code == 403
    r = client.post("/api/npa/registry", json={"acts": acts})
    assert r.json() == {
        "created": 2,
        "updated": 0,
        "skipped": ["gost: ГОСТ Р ИСО/МЭК МФС 10607-1-94", "unknown: 1"],
    }
    # Повтор ничего не меняет; новое название обновляет акт.
    acts[0]["title"] = "Информационная технология. Функция хэширования"
    assert client.post("/api/npa/registry", json={"acts": acts}).json()["updated"] == 1
    mine = {
        a["number"]: a for a in client.get("/api/npa/acts").json() if a["organization_id"] == 3000
    }
    assert mine["Р 34.11-2012"]["label"] == (
        "ГОСТ Р 34.11-2012 «Информационная технология. Функция хэширования»"
    )
    assert (
        mine["Р 34.11-2012"]["editions"] == [] and mine["Р 34.11-94"]["repealed_at"] == "2013-01-01"
    )


def test_gost_reference_checked_against_registry(sessions: sessionmaker[Session]) -> None:
    """Ссылка на отменённый ГОСТ — критично; на неизвестный — «проверьте, действует ли»."""
    from datetime import date

    from gosdoc.docs_check.npa import RegistryEntry, upsert_registry
    from gosdoc.docs_check.npa_refs import extract_refs

    with sessions.begin() as db:
        upsert_registry(
            db,
            [
                RegistryEntry(
                    "gost", "28147-89", None, "", "", date(2019, 6, 1), "Заменён: ГОСТ 34.12-2018."
                )
            ],
            None,
            None,
        )
    text = ["Шифрование по ГОСТ 28147–89 и ГОСТ Р 99999-2030."]
    with sessions() as db:
        old, unknown = (check_ref(db, 1, r, text, date.today()) for r in extract_refs(text))
    assert old[0].severity == "critical" and "ГОСТ 34.12-2018" in old[0].message
    assert old[0].norm.startswith("ГОСТ 28147-89")
    assert unknown[0].severity == "info" and "Стандарт не найден" in unknown[0].message


def repeal_24fz(c: TestClient, org: int) -> None:
    fz24 = next(
        a
        for a in c.get("/api/npa/acts").json()
        if a["organization_id"] == org and a["number"] == "24-ФЗ"
    )
    c.patch(f"/api/npa/acts/{fz24['id']}", json={"repealed_at": "2006-08-08"})


def test_ai_revision_proposes_text_with_tracked_changes(
    check_client: TestClient, make_user: MakeUser
) -> None:
    """Актуализация ИИ: правки только по неотклонённым замечаниям, «было/стало» и DOCX."""
    c = check_client
    org = 4000
    login(c, make_user(roles=["npa_admin", "user"], org_id=org).login)
    assert all(x["ok"] for x in upload_npa(c, ["59-fz-2006.docx", "59-fz-2024.docx", "24-fz.html"]))
    repeal_24fz(c, org)
    login(c, make_user(org_id=org).login)
    r = c.post(
        "/api/files", files={"file": ("порядок.docx", (NPA / "checked-document.docx").read_bytes())}
    )
    job = c.post("/api/docs-check/jobs", json={"file_ids": [r.json()["id"]]}).json()[0]
    assert c.get(f"/api/docs-check/jobs/{job['id']}/revision").status_code == 404
    findings = c.get(f"/api/docs-check/jobs/{job['id']}/report").json()["findings"]
    # Сотрудник отклоняет замечания к п. 1 — его модель не трогает.
    for f in findings:
        if f["doc_fragment"].startswith("1."):
            c.post(
                f"/api/docs-check/jobs/{job['id']}/findings/{f['id']}/verdict",
                json={"verdict": "rejected"},
            )

    # Пока актуализация в очереди, повторный запуск отклоняется, а новые отметки
    # на неё не влияют: замечания выбраны при нажатии кнопки.
    enqueue = c.app.dependency_overrides[get_enqueue]  # type: ignore[attr-defined]
    queued: list[int] = []
    c.app.dependency_overrides[get_enqueue] = lambda: lambda q, a, i: queued.append(i)  # type: ignore[attr-defined]
    assert c.post(f"/api/docs-check/jobs/{job['id']}/revise").status_code == 201
    assert c.post(f"/api/docs-check/jobs/{job['id']}/revise").status_code == 409
    late = next(f for f in findings if f["kind"] == "content")
    c.post(
        f"/api/docs-check/jobs/{job['id']}/findings/{late['id']}/verdict",
        json={"verdict": "rejected"},
    )
    enqueue()("docs_check", "process_docs_revise", queued[0])
    c.app.dependency_overrides[get_enqueue] = enqueue  # type: ignore[attr-defined]
    revision = c.get(f"/api/docs-check/jobs/{job['id']}/revision").json()
    assert revision["status"] == "done", revision
    result = revision["result"]
    (item,) = result["items"]
    assert item["original"].startswith("2.") and "30 дней" in item["revised"]
    assert "(в ред. от 04.08.2023)" in item["revised"]
    deleted = " ".join(o["text"] for o in item["diff"] if o["op"] == "delete")
    inserted = " ".join(o["text"] for o in item["diff"] if o["op"] == "insert")
    assert "60" in deleted and "30" in inserted and "02.05.2006)" in deleted
    assert len(item["changes"]) == 2
    assert all("ст. 12 ч. 1" in ch["norm"] and ch["finding_id"] for ch in item["changes"])
    assert result["prompt_version"] == "docs-revise-v1" and result["dropped"] == 0
    assert result["skipped"] == 0 and result["unmatched"] == 0

    doc = Document(io.BytesIO(c.get(f"/api/files/{result['docx_file_id']}/content").content))
    body = doc.element.body.xml
    assert ">60</w:delText>" in body and ">30</w:t>" in body
    assert any(cm.text.startswith("Актуализация ИИ:") for cm in doc.comments)

    login(c, make_user(org_id=org).login)  # чужая актуализация не видна и не запускается
    assert c.get(f"/api/docs-check/jobs/{job['id']}/revision").status_code == 404
    assert c.post(f"/api/docs-check/jobs/{job['id']}/revise").status_code == 404


def test_example_document_revision(check_client: TestClient, make_user: MakeUser) -> None:
    """Пример из examples/docs-check: правки по редакции, дате и сроку; по отменённому
    закону замена не названа — правки нет; верный абзац не трогается."""
    c = check_client
    org = 5000
    login(c, make_user(roles=["npa_admin", "user"], org_id=org).login)
    upload_npa(c, ["59-fz-2006.docx", "59-fz-2024.docx", "152-fz.docx", "24-fz.html"])
    repeal_24fz(c, org)
    r = c.post("/api/files", files={"file": (EXAMPLE.name, EXAMPLE.read_bytes())})
    job = c.post("/api/docs-check/jobs", json={"file_ids": [r.json()["id"]]}).json()[0]
    findings = c.get(f"/api/docs-check/jobs/{job['id']}/report").json()["findings"]
    assert {f["doc_fragment"][:4] for f in findings if f["severity"] != "info"} == {
        "1.1.",
        "1.2.",
        "1.3.",
        "2.1.",
    }

    c.post(f"/api/docs-check/jobs/{job['id']}/revise")
    result = c.get(f"/api/docs-check/jobs/{job['id']}/revision").json()["result"]
    revised = {it["original"][:4]: it["revised"] for it in result["items"]}
    assert set(revised) == {"1.1.", "1.2.", "2.1."}
    assert "(в ред. от 04.08.2023)" in revised["1.1."]
    assert "от 27.07.2006 № 152-ФЗ" in revised["1.2."]
    assert "в течение 30 дней" in revised["2.1."]
    assert result["paragraphs_total"] == 4 and result["dropped"] == 1  # 1.3: замены нет


def test_revise_prompt_edited_by_admin(
    check_client: TestClient, make_user: MakeUser, systems: list[str]
) -> None:
    """Системный промпт актуализации правит администратор организации; формат ответа —
    в коде, поэтому правки по-прежнему принимаются только со ссылкой на замечание."""
    c = check_client
    org = 6000
    admin = make_user(roles=["sys_admin", "npa_admin", "user"], org_id=org)
    url = "/api/admin/revise-prompt"
    login(c, (author := make_user(org_id=org)).login)
    assert c.get(url).status_code == 403 and c.put(url, json={"system": "x"}).status_code == 403

    login(c, admin.login)
    default = c.get(url).json()
    assert not default["custom"] and default["version"] == "docs-revise-v1"
    assert c.put(url, json={"system": "   "}).status_code == 400
    custom = c.put(url, json={"system": "Исправляй строго по замечаниям. {скобки}"}).json()
    assert custom["custom"] and custom["version"].startswith("docs-revise-v1+org-")
    audit = c.get("/api/admin/audit", params={"action": "docs_revise.prompt_updated"}).json()
    assert (audit[0]["object_type"], audit[0]["object_id"]) == ("revise_prompt", "docs_revise")
    upload_npa(c, ["59-fz-2006.docx", "59-fz-2024.docx"])

    def revise(user_login: str) -> dict:  # type: ignore[type-arg]
        login(c, user_login)
        r = c.post(
            "/api/files",
            files={"file": ("порядок.docx", (NPA / "checked-document.docx").read_bytes())},
        )
        job = c.post("/api/docs-check/jobs", json={"file_ids": [r.json()["id"]]}).json()[0]
        c.post(f"/api/docs-check/jobs/{job['id']}/revise")
        return c.get(f"/api/docs-check/jobs/{job['id']}/revision").json()["result"]  # type: ignore[no-any-return]

    result = revise(author.login)
    assert systems and set(systems) == {"Исправляй строго по замечаниям. {скобки}"}
    assert result["prompt_version"] == custom["version"] and result["items"]

    # Промпт выбран при нажатии: правка, сделанная пока задача в очереди, на неё не влияет.
    check_id = c.get("/api/docs-check/jobs").json()[0]["id"]
    enqueue = c.app.dependency_overrides[get_enqueue]  # type: ignore[attr-defined]
    queued: list[int] = []
    c.app.dependency_overrides[get_enqueue] = lambda: lambda q, a, i: queued.append(i)  # type: ignore[attr-defined]
    assert c.post(f"/api/docs-check/jobs/{check_id}/revise").status_code == 201
    c.app.dependency_overrides[get_enqueue] = enqueue  # type: ignore[attr-defined]
    login(c, admin.login)
    c.put(url, json={"system": "Позднее изменение"})
    systems.clear()
    enqueue()("docs_check", "process_docs_revise", queued[0])
    assert set(systems) == {"Исправляй строго по замечаниям. {скобки}"}

    # Другая организация работает со стандартным промптом.
    systems.clear()
    login(c, (other := make_user(roles=["npa_admin", "user"], org_id=org + 1)).login)
    upload_npa(c, ["59-fz-2006.docx", "59-fz-2024.docx"])
    revise(other.login)
    assert set(systems) == {default["default"]}

    # Стандартный текст и явный сброс возвращают файловую версию.
    login(c, admin.login)
    assert not c.put(url, json={"system": default["default"]}).json()["custom"]
    c.put(url, json={"system": "Другое"})
    assert c.delete(url).json()["version"] == "docs-revise-v1"
