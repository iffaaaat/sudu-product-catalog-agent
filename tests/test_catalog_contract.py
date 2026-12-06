"""Contract tests for the third-party CatalogService.

We cannot patch catalog/service.py or data/products.json, so these tests
record what the service ACTUALLY does. Tests named `test_..._ok` confirm a
documented behaviour. Tests named `test_finding_...` pin a deviation from the
documented behaviour; our own code works around each one.

If the vendor fixes a finding, its test fails -- that is the signal to
revisit the workaround.
"""

import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from catalog import CatalogService, ProductNotFound

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def svc():
    return CatalogService()


# -- the kit is untouched ---------------------------------------------------

def test_kit_files_are_unmodified():
    # sha256 of the files as cloned from aseriousco/product-catalog-kit
    # at commit a9a321d.
    expected = {
        "catalog/service.py": "1142959800d7f015db721505770db2dbb8e59cd422cea52d8b5edba15459e734",
        "data/products.json": "9ca80e1e5c48bff839866b343a9400f66f459ae2481be95f865cb787fa2cbde1",
    }
    for rel, digest in expected.items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel


# -- documented behaviour that holds -----------------------------------------

def test_get_product_ok(svc):
    assert svc.get_product("P-0001")["id"] == "P-0001"


def test_get_product_unknown_raises_ok(svc):
    with pytest.raises(ProductNotFound):
        svc.get_product("P-9999")


def test_search_async_returns_same_rows_as_search_ok(svc):
    sync_ids = [r["id"] for r in svc.search("cable")]
    async_ids = [r["id"] for r in asyncio.run(svc.search_async("cable"))]
    assert sync_ids == async_ids


def test_strict_paging_is_contiguous_ok(svc):
    full = [r["id"] for r in svc.search("cable", limit=100)]
    pages = [r["id"] for off in range(0, len(full), 3)
             for r in svc.search("cable", limit=3, offset=off)]
    assert pages == full


# -- findings: service.py -----------------------------------------------------

def test_finding_category_filter_is_ignored(svc):
    # search() builds a category-filtered list, then searches ALL rows anyway.
    rows = svc.search("cable", category="Fasteners")
    assert rows, "expected results despite the filter"
    assert all(r["category"] != "Fasteners" for r in rows)


def test_finding_get_product_returns_shared_mutable_row(svc):
    # Callers get the service's internal dict, not a copy: mutating it
    # corrupts the catalog for every later caller.
    row = svc.get_product("P-0001")
    original = row["price"]
    try:
        row["price"] = -1
        assert svc.get_product("P-0001")["price"] == -1
        assert svc.search("FST-HB-M12X50")[0]["price"] == -1
    finally:
        row["price"] = original


def test_finding_search_async_blocks_the_event_loop():
    # search_async only yields once (asyncio.sleep(0)) and then runs the
    # synchronous search on the loop thread. We prove it by making the
    # underlying search slow and checking that a concurrent heartbeat
    # coroutine could not run while it was working.
    import time

    svc = CatalogService()
    real_lookup = svc._index.lookup

    def slow_lookup(q):
        time.sleep(0.2)
        return real_lookup(q)

    svc._index.lookup = slow_lookup
    ticks = []

    async def heartbeat():
        for _ in range(10):
            ticks.append(time.perf_counter())
            await asyncio.sleep(0.01)

    async def main():
        hb = asyncio.create_task(heartbeat())
        await asyncio.sleep(0)  # let heartbeat start
        await svc.search_async("cable")
        await hb

    asyncio.run(main())
    biggest_gap = max(b - a for a, b in zip(ticks, ticks[1:]))
    assert biggest_gap >= 0.15  # the loop was frozen during the search


def test_finding_search_rows_carry_no_score(svc):
    # Ranking order is returned, but no score/confidence field.
    assert "score" not in svc.search("hex bolt")[0]


def test_finding_legacy_paging_snaps_offset_to_page_start():
    legacy = CatalogService(page_mode="legacy")
    strict = CatalogService()
    full = [r["id"] for r in strict.search("steel", limit=100)]
    got = [r["id"] for r in legacy.search("steel", limit=3, offset=1)]
    assert got == full[0:3]        # documented: skip 1 row -> full[1:4]
    assert got != full[1:4]


def test_finding_legacy_paging_never_runs_out():
    # Past the end it repeats the last page instead of returning [],
    # so a "page until empty" loop never terminates.
    legacy = CatalogService(page_mode="legacy")
    assert legacy.search("steel", limit=3, offset=300) != []


def test_finding_negative_offset_silently_returns_nothing(svc):
    assert svc.search("cable", limit=3, offset=-2) == []


# -- findings: data -----------------------------------------------------------

@pytest.fixture
def rows():
    return json.loads((ROOT / "data/products.json").read_text(encoding="utf-8"))


def test_finding_code_has_trailing_whitespace(rows):
    by_id = {r["id"]: r for r in rows}
    assert by_id["P-0011"]["code"] == "CBL-PVC-25 "


def test_finding_code_and_name_swapped(rows):
    p = {r["id"]: r for r in rows}["P-0055"]
    assert p["code"] == "Multi Purpose Lubricant Spray"
    assert p["name"] == "WD-40/400ML"


def test_finding_brand_stub_row_shadows_real_product(rows):
    by_id = {r["id"]: r for r in rows}
    assert by_id["P-0042"]["name"] == "TORQMAX"      # stub, no spec
    assert by_id["P-0043"]["code"] == "TORQMAX"      # the real wrench


def test_finding_duplicate_display_names(rows):
    names = [r["name"] for r in rows if r["name"] == "Cable Gland PG16"]
    assert len(names) == 2  # P-0017 nylon, P-0018 brass


def test_finding_inconsistent_category_spelling(rows):
    cats = {r["category"] for r in rows}
    assert {"Electrical", "Electricals"} <= cats


def test_finding_ids_not_all_in_p_format(rows):
    odd = sorted(r["id"] for r in rows if not r["id"].startswith("P-"))
    assert odd == ["0090012", "0090013"]


def test_finding_null_price_and_stock(rows):
    no_price = sorted(r["id"] for r in rows if r["price"] is None)
    no_stock = sorted(r["id"] for r in rows if r["stock"] is None)
    assert no_price == ["0090012", "P-0053"]
    assert no_stock == ["P-0008"]


def test_finding_one_row_exceeds_tool_budget(rows):
    over = [r["id"] for r in rows if len(json.dumps(r)) > 2000]
    assert over == ["P-0061"]


def test_finding_codes_collide_when_normalised(rows):
    # Two pairs of DIFFERENT products whose codes look the same to a human:
    #   P-0023 'MCB-63A-C' vs P-0024 'MCB–63A–C'  (hyphen vs en-dash)
    #   P-0030 'SW-2G-13A' vs P-0031 'sw-2g-13a'  (case only)
    # A normalised exact-code lookup can therefore match two products, and
    # a raw one makes 'MCB-63A-C' resolve to P-0023 only.
    import re
    from collections import defaultdict
    groups = defaultdict(list)
    for r in rows:
        groups[re.sub(r"[^A-Z0-9]", "", r["code"].upper())].append(r["id"])
    collisions = {k: sorted(v) for k, v in groups.items() if len(v) > 1}
    assert collisions == {"MCB63AC": ["P-0023", "P-0024"],
                          "SW2G13A": ["P-0030", "P-0031"]}
    by_id = {r["id"]: r for r in rows}
    assert "–" in by_id["P-0024"]["code"]
