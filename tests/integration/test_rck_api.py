"""Модуль РЦК через API: доступ, подготовка и утверждение документа, материалы ФЦК."""

import io
import itertools
import json
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from docx import Document
from fastapi.testclient import TestClient
from gosdoc.core.config import Settings, get_settings
from gosdoc.core.db import Job
from gosdoc.core.llm import LLMClient
from gosdoc.core.queue import get_enqueue
from gosdoc.core.storage import get_storage
from gosdoc.docs_check.npa import PgTextIndex
from gosdoc.docs_check.service import run_index_job
from gosdoc.rck.service import run_check_job, run_draft_job
from sqlalchemy.orm import Session, sessionmaker

from tests.conftest import MakeUser, login
from tests.npa_fakes import backends

pytestmark = pytest.mark.integration
ORGS = itertools.count(7000)  # своя организация на тест: материалы ведомственные
PROJECT = {
    "name": "Оптимизация сборки",
    "enterprise": "ООО «Завод»",
    "flow": "Сборка узла А",
    "data": {
        "started_on": "2026-12-01",
        "head_position": "Директор",
        "head_name": "И.И. Иванов",
        "pm_position": "Руководитель проекта",
        "pm_name": "П.П. Петров",
        "team": ["Иванов И.И., директор", "Петров П.П., руководитель проекта"],
    },
}
METHOD = [
    "1. Акт начала мероприятий подписывает руководитель предприятия и руководитель проекта.",
    "2. В акте указывается основание начала мероприятий и перечень планируемых мероприятий.",
]


def docx_bytes(paragraphs: list[str]) -> bytes:
    d = Document()
    for p in paragraphs:
        d.add_paragraph(p)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def docx_text(data: bytes) -> str:
    return "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)


@pytest.fixture
def prompts() -> list[str]:
    return []


@pytest.fixture
def answers() -> dict[str, object]:
    """Ответы «модели»; тест может их менять."""
    return {
        "draft": {
            "blocks": {
                "basis": ["Мероприятия начаты по инициативе предприятия, рост составит 35 %."],
                "works": ["Картирование потока", "Обучение рабочей группы"],
            },
            "sources": [
                {"n": 1, "quote": "подписывает руководитель предприятия и руководитель проекта"},
                {"n": 1, "quote": "акт утверждает министр экономического развития"},
            ],
        },
        "check": {"result": "yes", "quote": "Картирование потока", "comment": ""},
    }


@pytest.fixture
def rck(
    client: TestClient,
    sessions: sessionmaker[Session],
    prompts: list[str],
    answers: dict[str, object],
) -> TestClient:
    app = client.app
    storage = app.dependency_overrides[get_storage]()  # type: ignore[attr-defined]
    search = backends([])

    def handler(request: httpx.Request) -> httpx.Response:
        user = json.loads(request.content)["messages"][1]["content"]
        prompts.append(user)
        answer = answers["check" if user.startswith("Пункт чек-листа") else "draft"]
        content = json.dumps(answer, ensure_ascii=False)
        # Порядок фрагментов задаёт поиск: номер материала берётся из промпта по его пункту.
        if first := re.search(r"^\[(\d+)\] .*, п\. 1:", user, re.M):
            content = content.replace('"n": 1', f'"n": {first.group(1)}')
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    llm = LLMClient(Settings(), transport=httpx.MockTransport(handler))

    def run_now(queue: str, actor: str, item_id: int) -> None:
        if actor == "index_npa_edition":
            run_index_job(sessions, storage, search, get_settings(), item_id)
            assert search.text.chunks == {}  # type: ignore[attr-defined]  # во внешний индекс не попали
        else:
            run = {"process_rck_draft": run_draft_job, "process_rck_check": run_check_job}[actor]
            assert queue == "docs_check"
            run(sessions, llm, get_settings(), item_id)

    app.dependency_overrides[get_enqueue] = lambda: run_now  # type: ignore[attr-defined]
    return client


def new_document(c: TestClient, doc_type: str = "start_act") -> dict:  # type: ignore[type-arg]
    project = c.post("/api/rck/projects", json=PROJECT)
    assert project.status_code == 201, project.text
    r = c.post(f"/api/rck/projects/{project.json()['id']}/documents", json={"type": doc_type})
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def test_access(rck: TestClient, make_user: MakeUser) -> None:
    c, org = rck, next(ORGS)
    pm = make_user(roles=["rck_pm"], org_id=org, department="РЦК")
    login(c, pm.login)
    doc = new_document(c)
    url, project_url = f"/api/rck/documents/{doc['id']}", f"/api/rck/projects/{doc['project_id']}"

    login(c, make_user(org_id=org, department="РЦК").login)
    assert c.get("/api/rck/projects").status_code == 403
    for other in (
        make_user(roles=["rck_pm"], org_id=org, department="РЦК"),
        make_user(roles=["manager"], org_id=org, department="Другой"),
        make_user(roles=["manager"], org_id=next(ORGS), department="РЦК"),
    ):
        login(c, other.login)
        assert c.get("/api/rck/projects").json() == []
        assert c.get(url).status_code == c.get(project_url).status_code == 404
        assert c.get(f"{url}/file").status_code == 404

    login(c, make_user(roles=["manager"], org_id=org, department="РЦК").login)
    assert [p["id"] for p in c.get("/api/rck/projects").json()] == [doc["project_id"]]
    assert c.get(url).json()["can_edit"] is False
    assert c.put(url, json={}).status_code == 403
    assert c.post(f"{url}/draft").status_code == 403
    assert c.put(project_url, json=PROJECT).status_code == 403
    assert c.post("/api/rck/projects", json=PROJECT).status_code == 403


def test_document_lifecycle(rck: TestClient, make_user: MakeUser, prompts: list[str]) -> None:
    c, org = rck, next(ORGS)
    login(c, make_user(roles=["npa_admin"], org_id=org).login)
    form = {"kind": "methodical", "number": "МР-43-2026", "title": "Реализация программы"}
    files = [("files", ("mr.docx", docx_bytes(METHOD)))]
    loaded = c.post("/api/npa/upload", files=files, data=form).json()
    assert loaded[0]["ok"], loaded
    assert "МР-43-2026 «Реализация программы»" in loaded[0]["message"]

    pm = make_user(roles=["rck_pm"], org_id=org, department="РЦК")
    manager = make_user(roles=["manager"], org_id=org, department="РЦК")
    login(c, pm.login)
    doc = new_document(c)
    url = f"/api/rck/documents/{doc['id']}"
    assert doc["verified"] is False and doc["versions"] == []
    assert doc["values"]["enterprise"] == "ООО «Завод»"
    assert c.post(f"{url}/check").status_code == 400  # проверять ещё нечего

    assert c.post(f"{url}/draft").status_code == 202
    doc = c.get(url).json()
    assert doc["job"]["status"] == "done", doc["job"]
    assert "МР-43-2026" in prompts[0] and "Сборка узла А" in prompts[0]
    v1 = doc["versions"][0]
    assert v1["author_name"] is None
    # Выдуманная цитата отброшена, ссылку на пункт сформировал код.
    assert [s["norm"] for s in v1["meta"]["sources"]] == ["МР-43-2026 «Реализация программы», п. 1"]
    assert v1["meta"]["sources_dropped"] == 1
    assert [f["fragment"] for f in doc["review"]["facts"]] == ["35"]
    assert doc["review"]["missing"] == ["Номер", "Дата"]

    assert c.post(f"{url}/check").status_code == 202
    doc = c.get(url).json()
    assert {i["result"] for i in doc["versions"][0]["checks"]["items"]} == {"yes"}

    login(c, manager.login)
    r = c.post(f"{url}/approve", json={"digest": doc["digest"]})
    assert r.status_code == 400 and "Номер" in r.json()["detail"]

    login(c, pm.login)
    body = {**doc["body"], "basis": ["Мероприятия начаты по инициативе предприятия."]}
    edit = {"number": "1", "date": "2026-12-17", "fields": {}, "body": body}
    doc = c.put(url, json=edit).json()
    assert [v["version"] for v in doc["versions"]] == [1, 2]
    assert doc["review"]["facts"] == [] and doc["versions"][-1]["checks"] == {}
    assert c.put(url, json=edit).json()["versions"][-1]["version"] == 2  # без изменений
    assert c.put(url, json={**edit, "fields": {"нет": "x"}}).status_code == 422

    text = docx_text(c.get(f"{url}/file").content)
    assert "АКТ" in text and "2. Обучение рабочей группы" in text
    conclusion = docx_text(c.get(f"{url}/conclusion").content)
    for part in (
        "Наименование пилотного потока",
        "Форма не сверена с методическими рекомендациями ФЦК.",
        "МР-43-2026 «Реализация программы», п. 1: «подписывает",
        "Заключения сертификационных комиссий не загружены.",
        "Рекомендации по устранению",
    ):
        assert part in conclusion

    # Руководитель утверждает ровно то, что видел: правка полей и карточки отменяет просмотр.
    project_url = f"/api/rck/projects/{doc['project_id']}"
    c.put(url, json={**edit, "number": "999"})
    login(c, manager.login)
    assert c.post(f"{url}/approve", json={"digest": doc["digest"]}).status_code == 409
    login(c, pm.login)
    c.put(url, json=edit)
    c.post(f"{url}/check")
    assert c.get(url).json()["versions"][-1]["checks"]["items"]
    c.put(project_url, json={**PROJECT, "flow": "Другой поток"})
    changed = c.get(url).json()
    assert changed["digest"] != doc["digest"]
    assert changed["versions"][-1]["checks"] == {}  # проверялось другое содержание
    c.put(project_url, json=PROJECT)

    login(c, manager.login)
    r = c.post(f"{url}/approve", json={"digest": doc["digest"]})
    assert r.status_code == 200 and r.json()["status"] == "approved"

    login(c, pm.login)
    assert c.put(url, json=edit).status_code == 409
    # Правка карточки проекта не меняет утверждённый документ и заключение.
    before = [docx_text(c.get(f"{url}/{f}").content) for f in ("file", "conclusion")]
    renamed = {**PROJECT, "name": "Другой проект", "enterprise": "АО «Другое»"}
    assert c.put(project_url, json=renamed).status_code == 200
    assert "ООО «Завод»" in before[0]
    assert before == [docx_text(c.get(f"{url}/{f}").content) for f in ("file", "conclusion")]


def test_failed_model_keeps_written_text(
    rck: TestClient, make_user: MakeUser, answers: dict[str, object]
) -> None:
    c = rck
    login(c, make_user(roles=["rck_pm"], org_id=next(ORGS)).login)
    url = f"/api/rck/documents/{new_document(c)['id']}"
    written, answers["draft"] = answers["draft"], {}
    c.post(f"{url}/draft")
    doc = c.get(url).json()  # в новом документе остаётся заготовка с пометками
    assert doc["versions"][0]["meta"]["fallback"] and doc["review"]["placeholders"]
    answers["draft"] = written
    c.post(f"{url}/draft")
    body = c.get(url).json()["body"]
    answers["draft"] = {}
    c.post(f"{url}/draft")
    doc = c.get(url).json()
    assert doc["job"]["status"] == "failed" and "не изменён" in doc["job"]["error"]
    assert doc["body"] == body

    # Модель написала один раздел из двух: второй остаётся прежним, а не заготовкой.
    answers["draft"] = {"blocks": {"basis": ["Новое основание."]}}
    c.post(f"{url}/draft")
    doc = c.get(url).json()
    assert doc["body"] == {"basis": ["Новое основание."], "works": body["works"]}
    assert doc["versions"][-1]["meta"]["kept"] == ["works"]


def test_draft_keeps_manual_blocks(
    rck: TestClient, make_user: MakeUser, prompts: list[str]
) -> None:
    c = rck
    login(c, make_user(roles=["rck_pm"], org_id=next(ORGS)).login)
    doc = new_document(c)
    url = f"/api/rck/documents/{doc['id']}"

    def save(**blocks: list[str]) -> None:
        body = {**c.get(url).json()["body"], **blocks}
        r = c.put(url, json={"number": "", "date": None, "fields": {}, "body": body})
        assert r.status_code == 200, r.text

    def redraft() -> dict:  # type: ignore[type-arg]
        assert c.post(f"{url}/draft").status_code == 202
        return c.get(url).json()  # type: ignore[no-any-return]

    # Раздел, вписанный ещё до первой подготовки, и повторные подготовки подряд.
    save(works=["Свои мероприятия."])
    for _ in range(2):
        doc = redraft()
        assert doc["job"]["status"] == "done", doc["job"]
        assert doc["body"]["works"] == ["Свои мероприятия."]
        assert "по инициативе предприятия" in doc["body"]["basis"][0]
        assert doc["versions"][-1]["meta"]["manual"] == ["works"]
    assert "- works:" not in prompts[-1] and "- basis:" in prompts[-1]

    save(basis=["Своё основание."])
    doc = redraft()
    assert doc["job"]["status"] == "failed" and "вручную" in doc["job"]["error"]

    save(works=[])  # очищенный раздел снова пишет модель
    assert redraft()["body"] == {
        "basis": ["Своё основание."],
        "works": ["Картирование потока", "Обучение рабочей группы"],
    }


def test_empty_fields_come_from_earlier_document(
    rck: TestClient, make_user: MakeUser, prompts: list[str]
) -> None:
    c = rck
    login(c, make_user(roles=["rck_pm"], org_id=next(ORGS)).login)
    act = new_document(c)

    def create(doc_type: str) -> str:
        r = c.post(f"/api/rck/projects/{act['project_id']}/documents", json={"type": doc_type})
        return f"/api/rck/documents/{r.json()['id']}"

    def fill(url: str, **fields: object) -> dict:  # type: ignore[type-arg]
        r = c.put(url, json={"number": "", "date": None, "fields": fields, "body": None})
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    meeting, order = create("protocol_meeting"), create("order_responsible")
    assert c.get(order).json()["values"]["enterprise"] == "ООО «Завод»"  # пока только карточка
    assert c.get(order).json()["inherited"] == {}

    first = f"/api/rck/documents/{act['id']}"
    fill(first, enterprise="АО «Новое»", head_name="С.С. Сидоров")
    fill(meeting, participants=["Гость"], chair_name="Г.Г. Гость")
    doc = c.get(order).json()
    assert doc["values"]["enterprise"] == "АО «Новое»"
    assert doc["values"]["head_name"] == "С.С. Сидоров"
    assert doc["values"]["head_position"] == "Директор"  # в акте не вводили — из карточки
    assert doc["inherited"]["enterprise"] == "Акт начала мероприятий"
    c.post(f"{order}/draft")
    assert "АО «Новое»" in prompts[-1] and "ООО «Завод»" not in prompts[-1]
    assert "АО «Новое»" in docx_text(c.get(f"{order}/file").content)

    # Участники и председатель одного совещания в другие документы не переходят.
    walk = c.get(create("protocol_walk")).json()
    assert walk["values"]["participants"] == PROJECT["data"]["team"]  # type: ignore[index]
    # Введённое в самом документе важнее, а на более ранние документы оно не влияет.
    assert fill(order, enterprise="ПАО «Третье»")["values"]["enterprise"] == "ПАО «Третье»"
    assert c.get(first).json()["values"]["enterprise"] == "АО «Новое»"
    assert c.get(meeting).json()["values"]["enterprise"] == "АО «Новое»"


def test_entered_text_is_tidied_on_save(rck: TestClient, make_user: MakeUser) -> None:
    c = rck
    login(c, make_user(roles=["rck_pm"], org_id=next(ORGS)).login)
    data = {"head_name": "иванов и.и.", "team": ["петров п.п., мастер"], "pm_position": "ведущий"}
    card = {"name": "проект", "enterprise": "ооо «завод»", "flow": "сборка", "data": data}
    project = c.post("/api/rck/projects", json=card).json()
    assert (project["name"], project["enterprise"]) == ("Проект", "ООО «Завод»")
    assert project["data"]["head_name"] == "Иванов И.И."
    assert project["data"]["team"] == ["Петров П.П., мастер"]

    r = c.post(f"/api/rck/projects/{project['id']}/documents", json={"type": "order_responsible"})
    url = f"/api/rck/documents/{r.json()['id']}"
    c.put(url, json={"fields": {}, "body": {"orders": ["обучить смену."]}})
    fields = {"head_name": "петров", "control": "сидоров, мастер", "notes": "как есть"}
    doc = c.put(url, json={"fields": fields, "body": {"orders": ["обучить смену."]}}).json()
    assert doc["fields"] == {
        "head_name": "Петров",
        "control": "Сидоров, мастер",
        "notes": "как есть",
    }
    assert doc["body"]["orders"] == ["Обучить смену."] and len(doc["versions"]) == 1


def test_tables_are_shared_between_documents(
    rck: TestClient, make_user: MakeUser, answers: dict[str, object], prompts: list[str]
) -> None:
    c = rck
    login(c, make_user(roles=["rck_pm"], org_id=next(ORGS)).login)
    first = new_document(c, "final_deck")  # презентация создана раньше форм с данными
    project = f"/api/rck/projects/{first['project_id']}"
    deck = f"/api/rck/documents/{first['id']}"

    def fill(doc_type: str, **fields: object) -> dict:  # type: ignore[type-arg]
        doc = c.post(f"{project}/documents", json={"type": doc_type}).json()
        r = c.put(f"/api/rck/documents/{doc['id']}", json={"fields": fields, "body": None})
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    rows = [{"name": "выработка", "unit": "шт.", "before": "10", "target": "12", "after": "13"}]
    numbers = fill("project_numbers", metrics=rows)
    assert numbers["values"]["metrics"][0]["percent"] == "30"
    assert numbers["fields"]["metrics"][0]["name"] == "Выработка"
    saving = {"name": "Брак", "unit": "шт.", "before": "50", "after": "30", "volume": "1000"}
    effect = fill("economic_effect", savings=[saving], costs=[{"name": "Доска", "amount": "5000"}])
    assert effect["values"]["net"] == "15\u00a0000"

    doc = c.get(deck).json()
    assert doc["values"]["metrics"][0]["after"] == "13" and doc["values"]["effect"] == "15\u00a0000"
    assert doc["inherited"]["economic_effect.net"] == "Фактический экономический эффект"
    answers["draft"] = {"blocks": {"goal": ["Эффект 15 000 руб."], "plans": ["Стандарт."]}}
    c.post(f"{deck}/draft")
    assert "Изменение, %: 30" in prompts[-1]
    assert c.get(deck).json()["review"]["facts"] == []
    r = c.get(f"{deck}/file")
    assert r.status_code == 200 and "presentationml" in r.headers["content-type"]

    # Новый незаполненный документ не подменяет заполненный, неполный расчёт не передаётся.
    c.post(f"{project}/documents", json={"type": "project_numbers"})
    assert c.get(deck).json()["values"]["metrics"][0]["after"] == "13"
    costs = [{"name": "Доска", "amount": "5000"}, {"name": "Станок"}]
    assert "net" not in fill("economic_effect", savings=[saving], costs=costs)["values"]
    assert "Чистый эффект за первый год, руб." in c.get(deck).json()["review"]["missing"]

    # Презентация цикла берёт данные только из формы того же цикла.
    action = {"problem": "Поиск", "cause": "Нет мест", "action": "5С", "person": "иванов и.и."}
    fill("cycle_form", cycle="1", period="Январь", actions=[action])
    fill("cycle_form", cycle="2", period="Февраль")
    assert fill("cycle_deck")["values"].get("period") is None
    report = fill("cycle_deck", cycle="1")
    assert report["values"]["period"] == "Январь"
    assert report["values"]["actions"][0]["person"] == "Иванов И.И."
    cycles = [d["cycle"] for d in c.get(project).json()["documents"] if d["type"] == "cycle_form"]
    assert cycles == ["1", "2"]


def test_form_without_text(rck: TestClient, make_user: MakeUser) -> None:
    c, org = rck, next(ORGS)
    pm = make_user(roles=["rck_pm"], org_id=org, department="РЦК")
    manager = make_user(roles=["manager"], org_id=org, department="РЦК")
    login(c, pm.login)
    url = f"/api/rck/documents/{new_document(c, 'attendance')['id']}"
    assert c.post(f"{url}/draft").status_code == 400  # модели писать нечего
    people = [{"name": "петров пётр", "position": "слесарь", "unit": "цех 1"}]
    fields = {"topic": "5С", "place": "Класс", "hours": "8", "people": people}
    bad = {"fields": {**fields, "hours": "восемь"}, "body": {}}
    assert "не число" in c.put(url, json=bad).json()["detail"]
    doc = c.put(url, json={"date": "2026-12-17", "fields": fields, "body": {}}).json()
    assert len(doc["versions"]) == 1 and doc["review"]["missing"] == []
    table = Document(io.BytesIO(c.get(f"{url}/file").content)).tables[0]
    assert [x.text for x in table.rows[1].cells] == ["1", "Петров Пётр", "Слесарь", "Цех 1", ""]
    assert c.get(f"{url}/conclusion").status_code == 200
    login(c, manager.login)
    assert c.post(f"{url}/approve", json={"digest": doc["digest"]}).status_code == 200


def test_edit_during_generation_wins(
    rck: TestClient, make_user: MakeUser, sessions: sessionmaker[Session]
) -> None:
    c = rck
    login(c, make_user(roles=["rck_pm"], org_id=next(ORGS)).login)
    url = f"/api/rck/documents/{new_document(c)['id']}"
    body = {"basis": ["Свой текст."], "works": ["Работа."]}

    def edit_then_answer(_: httpx.Request) -> httpx.Response:
        c.put(url, json={"number": "7", "date": None, "fields": {}, "body": body})
        content = json.dumps({"blocks": {"basis": ["Текст модели."], "works": ["Работа модели."]}})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    llm = LLMClient(Settings(), transport=httpx.MockTransport(edit_then_answer))
    app = c.app
    app.dependency_overrides[get_enqueue] = lambda: (  # type: ignore[attr-defined]
        lambda _queue, _actor, job_id: run_draft_job(sessions, llm, get_settings(), job_id)
    )
    c.post(f"{url}/draft")
    doc = c.get(url).json()
    assert doc["body"] == body and doc["job"]["status"] == "failed"


def test_lost_job_does_not_block_document(
    rck: TestClient, make_user: MakeUser, sessions: sessionmaker[Session]
) -> None:
    c = rck
    login(c, make_user(roles=["rck_pm"], org_id=next(ORGS)).login)
    url = f"/api/rck/documents/{new_document(c)['id']}"

    def broken(*_: object) -> None:
        raise ConnectionError("брокер недоступен")

    overrides = c.app.dependency_overrides  # type: ignore[attr-defined]
    overrides[get_enqueue] = lambda: broken
    c.post(f"{url}/draft")
    job = c.get(url).json()["job"]
    assert job["status"] == "failed" and "Очередь" in job["error"]

    overrides[get_enqueue] = lambda: lambda *_: None  # задача поставлена, воркер её потерял
    job_id = c.post(f"{url}/draft").json()["job_id"]
    assert c.get(url).json()["job"]["status"] == "queued"
    with sessions.begin() as db:
        db.get_one(Job, job_id).created_at = datetime.now(UTC) - timedelta(hours=3)
    assert c.get(url).json()["job"]["status"] == "failed"


def test_materials_are_not_norms_for_document_check(
    rck: TestClient, make_user: MakeUser, sessions: sessionmaker[Session]
) -> None:
    c, org = rck, next(ORGS)
    login(c, make_user(roles=["npa_admin"], org_id=org).login)
    files = [("files", ("mr.docx", docx_bytes(METHOD)))]
    assert c.post("/api/npa/upload", files=files).json()[0]["ok"] is False  # вид не указан
    for bad in ({"kind": "methodical"}, {"kind": "order", "number": "1"}):
        assert c.post("/api/npa/upload", files=files, data=bad).status_code == 400
    form = {"kind": "commission_report", "number": "Энская область, 2025"}
    assert c.post("/api/npa/upload", files=files, data=form).json()[0]["ok"]
    query = "основание начала мероприятий"
    assert PgTextIndex(sessions, ["commission_report"]).search(query, org, 5)
    assert PgTextIndex(sessions, ["methodical"]).search(query, org, 5) == []
    assert PgTextIndex(sessions, ["commission_report"]).search(query, org + 100000, 5) == []
    found = PgTextIndex(sessions).search(query, org, 50)
    own = PgTextIndex(sessions, ["commission_report"]).search(query, org, 50)
    assert not set(found) & set(own)


def test_form_template(rck: TestClient, make_user: MakeUser) -> None:
    c, org = rck, next(ORGS)
    admin = make_user(roles=["sys_admin"], org_id=org)

    def put(text: str) -> httpx.Response:
        files = {"file": ("бланк.docx", docx_bytes([text]))}
        file_id = c.post("/api/files", files=files).json()["id"]
        return c.put("/api/rck/templates/start_act", json={"file_id": file_id})

    login(c, admin.login)
    assert put("{{ неизвестное }}").status_code == 400
    assert put("{{ enterprise }}").status_code == 400  # нет ни одного блока текста
    template = "БЛАНК {{ enterprise }} № {{ number }}: {% for p in works %}{{ p }}; {% endfor %}"
    assert put(template).status_code == 204
    # Настройки организации сохраняются отдельно и бланк не стирают.
    assert c.put("/api/admin/organization", json={"signer_name": "И.И."}).status_code == 200
    listed = {t["type"]: t["file_name"] for t in c.get("/api/rck/templates").json()}
    assert listed["start_act"] == "бланк.docx" and listed["protocol_walk"] is None

    login(c, make_user(roles=["rck_pm"], org_id=org).login)
    assert c.get("/api/rck/templates").status_code == 403
    url = f"/api/rck/documents/{new_document(c)['id']}"
    c.post(f"{url}/draft")
    text = docx_text(c.get(f"{url}/file").content)
    assert text == "БЛАНК ООО «Завод» № _____: Картирование потока; Обучение рабочей группы; "

    login(c, admin.login)
    assert c.delete("/api/rck/templates/start_act").status_code == 204
