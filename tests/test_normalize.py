from catalog_agent.services.normalize import compact, norm_text, tokens


def test_en_dash_becomes_hyphen():
    assert norm_text("MCB–63A–C") == "mcb-63a-c"


def test_trailing_whitespace_and_case():
    assert norm_text("  CBL-PVC-25 ") == "cbl-pvc-25"


def test_decimal_zero_dropped_but_real_decimals_kept():
    assert tokens("Armoured Cable 6.0mm") == ["armoured", "cable", "6mm"]
    assert tokens("PVC Cable 2.5mm") == ["pvc", "cable", "2.5mm"]


def test_compact_joins_codes_and_brand_names():
    assert compact("WD-40/400ML") == "wd40400ml"
    assert compact("wd40") in compact("WD-40/400ML")
    assert compact("CBL-PVC-25 ") == compact("CBL-PVC-25")


def test_stopwords_removed():
    assert tokens("hard hat with vents") == ["hard", "hat", "vents"]
