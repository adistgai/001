"""Testy uniwersalnego buildera poziomów ligowych."""

from src.league_levels import level_for_league, level_label, normalize_league_name


def test_known_map_poland_england_usa_cyprus():
    assert level_for_league("poland", "Ekstraklasa") == 1
    assert level_for_league("poland", "Division 1") == 2
    assert level_for_league("poland", "Division 2") == 3
    assert level_for_league("poland", "III Liga – Group I") == 4
    assert level_for_league("poland", "III Liga – Group IV") == 4

    assert level_for_league("england", "Premier League") == 1
    assert level_for_league("england", "Championship") == 2
    assert level_for_league("england", "League One") == 3
    assert level_for_league("england", "League Two") == 4
    assert level_for_league("england", "National League") == 5
    assert level_for_league("england", "National League North") == 6
    assert level_for_league("england", "National League South") == 6
    assert level_for_league("england", "NPL Premier Division") == 7
    assert level_for_league("england", "Isthmian League Premier Division") == 7
    assert level_for_league("england", "Southern League Premier Central") == 8
    assert level_for_league("england", "Southern League Premier South") == 8

    assert level_for_league("usa", "MLS") == 1
    assert level_for_league("usa", "USL") == 2
    assert level_for_league("usa", "USL League One") == 3
    assert level_for_league("usa", "MLS Next Pro") == 3

    assert level_for_league("cyprus", "Cyprus League") == 1


def test_universal_rules_for_other_countries():
    assert level_for_league("norway", "Division 1") == 1  # reguła uniwersalna z tokenu Division N
    assert level_for_league("norway", "2nd Division") == 2
    assert level_for_league("czechia", "I Liga") == 1
    assert level_for_league("czechia", "II Liga") == 2
    assert level_for_league("romania", "Liga III") == 3
    assert level_for_league("spain", "Primera Division") == 1
    assert level_for_league("germany", "Bundesliga") == 1
    assert level_for_league("somewhere", "Premier League") == 1
    assert level_for_league("somewhere", "Championship") == 2


def test_unclassified_and_labels():
    assert level_for_league("somewhere", "Regional Amateur League") is None
    assert level_for_league("poland", None) is None
    assert level_for_league("poland", "  ") is None
    assert level_label(1) == "L1"
    assert level_label(8) == "L8"
    assert level_label(None) == "unclassified"


def test_normalize_league_name_ignores_dashes_and_case():
    assert normalize_league_name("III Liga – Group I") == "iii liga group i"
    assert level_for_league("POLAND", "iii liga - group ii") == 4
