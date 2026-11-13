from app.pipeline.tagging import hits, label, tag
from app.settings import config

CFG = config()["tags"]


def test_capitalised_keywords_match_case_sensitively():
    assert hits("US lawmakers act", ["US"]) == 1
    assert hits("tell us more", ["US"]) == 0
    assert hits("AI chips", ["AI"]) == 1
    assert hits("he said", ["AI"]) == 0
    assert hits("The Euro slipped", ["euro"]) == 1
    assert hits("Europe", ["euro"]) == 0  # whole words only


def test_strongest_place_wins_the_label():
    t = tag("Zelensky welcomes US bringing Europe into Russia-Ukraine peace talks", "", CFG)
    assert t.where == "russia_ukraine"
    assert label(t, CFG) == "Ukraine"


def test_tech_label_comes_first():
    t = tag("Nvidia CEO Huang resigns with immediate effect", "US lawmakers react", CFG)
    assert "ai_tech" in t.topics and label(t, CFG) == "Tech"


def test_sports_pieces_are_skipped():
    t = tag("Canada names Olympic hockey roster", "", CFG)
    assert t.skip and not t.relevant


def test_untagged_story_is_world():
    t = tag("Missing teen found alive after six days", "", CFG)
    assert not t.relevant and label(t, CFG) == "World"
