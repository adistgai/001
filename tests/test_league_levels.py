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
    assert level_for_league("italy", "Serie B") == 2
    assert level_for_league("brazil", "Serie D") == 4
    assert level_for_league("germany", "2 Bundesliga") == 2
    assert level_for_league("turkey", "1 Lig") == 1
    assert level_for_league("czech-republic", "1 Liga") == 1
    assert level_for_league("portugal", "Segunda Liga") == 2
    assert level_for_league("spain", "Segunda RFEF – Group 1") == 4
    assert level_for_league("greece", "Super League") == 1
    assert level_for_league("scotland", "Premiership") == 1
    assert level_for_league("japan", "J-League") == 1
    assert level_for_league("south-korea", "K League 1") == 1
    assert level_for_league("spain", "LaLiga") == 1
    assert level_for_league("spain", "LaLiga2") == 2
    assert level_for_league("france", "Ligue 2") == 2
    assert level_for_league("mexico", "Liga MX") == 1
    assert level_for_league("netherlands", "Eerste Divisie") == 2
    assert level_for_league("netherlands", "Eredivisie") == 1


def test_builder_iteration_2027_01_01():
    # Reguły generyczne z listy unclassified.
    assert level_for_league("romania", "Liga 1") == 1
    assert level_for_league("peru", "Liga 2") == 2
    assert level_for_league("tunisia", "Ligue Professionnelle 1") == 1
    assert level_for_league("argentina", "Primera B Nacional") == 2
    assert level_for_league("chile", "Primera B") == 2
    assert level_for_league("spain", "Primera RFEF – Group 1") == 3
    assert level_for_league("spain", "Tercera RFEF – Group 7") == 5
    assert level_for_league("france", "National") == 3
    assert level_for_league("france", "National 2 – Group A") == 4
    assert level_for_league("switzerland", "Challenge League") == 2
    assert level_for_league("switzerland", "Promotion League") == 3
    assert level_for_league("denmark", "Superliga") == 1
    assert level_for_league("japan", "J3 League") == 3
    assert level_for_league("germany", "Regionalliga West") == 4
    assert level_for_league("austria", "Regionalliga East") == 3
    assert level_for_league("finland", "Kakkonen Group B") == 3
    assert level_for_league("portugal", "Campeonato de Portugal – Group C") == 4
    assert level_for_league("australia", "NPL Victoria") == 2
    assert level_for_league("australia", "NSW League One") == 3
    assert level_for_league("australia", "Victoria Premier League") == 3
    assert level_for_league("australia", "Northern NSW State League") == 3
    assert level_for_league("dominican-republic", "LDF") == 1
    # Jawna mapa: znane ligi spoza PL/EN/USA/CY.
    assert level_for_league("argentina", "Torneo Betano") == 1
    assert level_for_league("colombia", "Liga Aguila") == 1
    assert level_for_league("russia", "FNL") == 2
    assert level_for_league("belgium", "Jupiler League") == 1
    assert level_for_league("sweden", "Superettan") == 2
    assert level_for_league("norway", "OBOS-Ligaen") == 2
    assert level_for_league("scotland", "League Two") == 4
    assert level_for_league("india", "ISL") == 1
    assert level_for_league("india", "I-League") == 2
    assert level_for_league("serbia", "Prva Liga") == 2
    assert level_for_league("slovenia", "Prva Liga") == 1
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
