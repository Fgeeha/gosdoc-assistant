from datetime import date

from gosdoc.docs_check.checker import quote_in
from gosdoc.docs_check.npa_refs import extract_refs, parse_date

from rag.chunker import chunk_act
from rag.search import rrf


def test_extract_refs_variants() -> None:
    refs = extract_refs(
        [
            "В соответствии с частью 1 статьи 12 Федерального закона от 02.05.2006 № 59-ФЗ «О порядке» (в ред. от 27.07.2010)",
            "согласно ст. 9 Федерального закона от 27 июля 2006 г. N 152-ФЗ и ст. 5 152-ФЗ",
            "постановлением Правительства РФ от 15.06.2009 № 477 и ГОСТ Р 7.0.97-2016",
        ]
    )
    got = [(r.key, r.path, r.edition_date, r.paragraph) for r in refs]
    assert got == [
        ("federal_law:59-ФЗ:2006", "ст. 12 ч. 1", date(2010, 7, 27), 0),
        ("federal_law:152-ФЗ:2006", "ст. 9", None, 1),
        ("federal_law:152-ФЗ", "ст. 5", None, 1),  # без даты — год неизвестен
        ("government_decree:477:2009-06-15", None, None, 2),
        ("gost:Р7.0.97-2016", None, None, 2),
    ]
    assert parse_date("31 февраля 2020") is None
    # ГОСТ: тире из Word, точка в конце предложения, номер части, ИСО/МЭК/ЕН/IEC, латинская P.
    gost = extract_refs(
        [
            "хеш-функции по ГОСТ Р 34.11-2012. Оформление — ГОСТ Р 7.0.97–2016, ГОСТ 2.105 - 95",
            "ГОСТ Р ИСО 5832-11-2014, ГОСТ Р МЭК 62443-3-3-2016, ГОСТ Р ЕН ИСО 2719-2008",
            "ГОСТ Р ИСО/МЭК 27001-2021; ГОСТ IEC 61508-1-2012; ГОСТ P 34.10-2012",
        ]
    )
    assert [r.key for r in gost] == [
        "gost:Р34.11-2012",
        "gost:Р7.0.97-2016",
        "gost:2.105-95",
        "gost:РИСО5832-11-2014",
        "gost:РМЭК62443-3-3-2016",
        "gost:РЕНИСО2719-2008",
        "gost:РИСО/МЭК27001-2021",
        "gost:IEC61508-1-2012",
        "gost:Р34.10-2012",
    ]
    assert gost[1].number == "Р 7.0.97-2016" and gost[8].number == "Р 34.10-2012"
    regional = extract_refs(
        [
            "по статье 5 Закона Волгоградской области от 08.04.2005 № 1045-ОД и "
            "законом Волгоградской области от 11 июня 2008 г. № 1693-од, "
            "а также Федеральным законом от 02.05.2006 № 59-ФЗ"
        ]
    )
    assert [(r.key, r.path) for r in regional] == [
        ("regional_law:1045-ОД:2005", "ст. 5"),
        ("regional_law:1693-ОД:2008", None),
        ("federal_law:59-ФЗ:2006", None),
    ]


def test_chunker_paths_and_long_parts() -> None:
    text = "Статья 3. Понятия\n1. Первое.\n2. Второе:\n1) пункт;\n2) ещё пункт.\nСтатья 4. Другое\nТекст без частей."
    assert [c.path for c in chunk_act(text)] == [
        "ст. 3 ч. 1",
        "ст. 3 ч. 2",
        "ст. 3 ч. 2 п. 1",
        "ст. 3 ч. 2 п. 2",
        "ст. 4",
    ]
    long = "Статья 1. А\n1. " + " ".join(["Предложение номер один."] * 200)
    pieces = chunk_act(long, max_chars=500)
    assert len(pieces) > 1 and all(p.path == "ст. 1 ч. 1" and len(p.text) <= 500 for p in pieces)


def test_quote_verification_and_rrf() -> None:
    source = "Письменное обращение «рассматривается» в течение 30 дней со дня его регистрации."
    assert quote_in("рассматривается в течение 30 дней", source)
    assert quote_in("РАССМАТРИВАЕТСЯ  в течение\n30 дней", source)
    assert not quote_in("рассматривается в течение 60 дней", source)
    assert not quote_in("30 дней", source)  # слишком короткая цитата ничего не доказывает
    assert rrf([["a", "b", "c"], ["c", "a"]])[:2] == ["a", "c"]
