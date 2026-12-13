"""Overture Maps source: local search over a downloaded country file. No network: a tiny file is built here."""
import duckdb
import pytest

from app.outbound import offers, overture

ROWS = [
    # id, name, basic_category, category, websites, city, cc, confidence, status
    ("p1", "Gulf Build Contracting", "building_or_construction_service", "building_or_construction_service",
     ["http://www.gulfbuild.example/"], "الدوحة", "QA", 0.95, "open"),
    ("p2", "Gulf Build (branch)", "building_or_construction_service", "building_or_construction_service",
     ["https://gulfbuild.example/contact"], "الدوحة", "QA", 0.90, "open"),        # same website: one result
    ("p3", "Desert Cranes", "building_or_construction_service", "engineering_service",
     ["https://desertcranes.example/"], "الريان", "QA", 0.92, "open"),            # other city
    ("p4", "No Site Builders", "building_or_construction_service", "building_or_construction_service",
     None, "الدوحة", "QA", 0.99, "open"),                                            # no website: skipped
    ("p5", "Old Works", "building_or_construction_service", "building_or_construction_service",
     ["https://oldworks.example/"], "الدوحة", "QA", 0.97, "permanently_closed"),     # closed: skipped
    ("p6", "Maybe Builders", "building_or_construction_service", "building_or_construction_service",
     ["https://maybe.example/"], "الدوحة", "QA", 0.30, "open"),                       # low confidence: skipped
    ("p8", "Insta Builders", "building_or_construction_service", "building_or_construction_service",
     ["https://www.instagram.com/instabuilders/"], "الدوحة", "QA", 0.96, "open"),  # social page: skipped
    ("p7", "Smile Dental", "health_care", "dental_clinic",
     ["https://smile.example/"], "Doha", "QA", 0.95, "open"),                         # wrong category
]


@pytest.fixture
def qatar(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERTURE_DIR", str(tmp_path))
    con = duckdb.connect()
    con.execute("""CREATE TABLE t (id VARCHAR, name VARCHAR, basic_category VARCHAR, category VARCHAR,
                   websites VARCHAR[], phones VARCHAR[], city VARCHAR, cc VARCHAR, confidence DOUBLE,
                   operating_status VARCHAR, lon DOUBLE, lat DOUBLE, release VARCHAR)""")
    for r in ROWS:
        con.execute("INSERT INTO t VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, 51.5, 25.3, '2026-11-18.0')", list(r))
    con.execute(f"COPY t TO '{tmp_path / 'QA.parquet'}' (FORMAT parquet)")
    return tmp_path


def test_search_finds_contractors_in_doha_typed_in_english(qatar):
    out = overture.search(offers.FLOWSENSE.overture["Construction companies"], "Doha", "Qatar")
    assert [o["name"] for o in out] == ["Gulf Build Contracting"]
    o = out[0]
    assert o["domain"] == "gulfbuild.example" and o["country"] == "Qatar" and o["source"] == "overture"
    assert o["city"] == "الدوحة"  # what the record says, not what was typed
    assert o["source_url"].startswith("https://explore.overturemaps.org/#18/25.3")


def test_empty_city_searches_the_whole_country(qatar):
    out = overture.search(offers.FLOWSENSE.overture["Construction companies"], "", "QA")
    assert {o["domain"] for o in out} == {"gulfbuild.example", "desertcranes.example"}


def test_country_names_and_coverage():
    assert overture.country_code("UAE") == "AE" and overture.country_code("United Kingdom") == "GB"
    with pytest.raises(ValueError, match="covers"):
        overture.country_code("Narnia")


def test_a_country_must_be_downloaded_first(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERTURE_DIR", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="Download Qatar"):
        overture.search(["contractor"], "Doha", "Qatar")
    assert overture.status()["QA"]["downloaded"] is False


def test_every_offer_label_has_overture_categories():
    for o in offers.OFFERS.values():
        assert set(o.overture) == set(o.categories)
