"""Tests for GlossaryManager profile management and longest-match pre-tokenization."""

from pathlib import Path

import pytest

from glossary_manager import GlossaryManager


def test_default_general_profile_created(tmp_path: Path) -> None:
    gm = GlossaryManager(tmp_path / "glossaries")
    profiles = gm.list_profiles()
    assert len(profiles) == 1
    assert profiles[0]["profile_name"] == "general"
    assert profiles[0]["language"] == "ja"


def test_longest_match_pre_tokenization_and_profile_override(tmp_path: Path) -> None:
    gm = GlossaryManager(tmp_path / "glossaries")
    gm.add_term("general", "怪盗団", "かいとうだん", "Phantom Thieves (general)", romaji="kaitoudan")
    gm.add_term("general", "魔王", "まおう", "Demon King", romaji="maou")

    gm.create_profile("persona5", "Persona 5 Royal")
    gm.add_term(
        "persona5",
        "心の怪盗団",
        "こころのかいとうだん",
        "Phantom Thieves of Hearts",
        romaji="kokoro no kaitoudan",
    )
    # Override general.json entry in active profile
    gm.add_term("persona5", "魔王", "まおう", "Shadow Lord (P5 Override)", romaji="maou")

    sentence = "心の怪盗団は魔王を倒した！"
    segments = gm.pre_tokenize(sentence, profile_name="persona5")

    assert segments[0].is_glossary is True
    assert segments[0].text == "心の怪盗団"
    assert segments[0].entry is not None
    assert segments[0].entry.meaning == "Phantom Thieves of Hearts"

    assert segments[1].is_glossary is False
    assert segments[1].text == "は"

    assert segments[2].is_glossary is True
    assert segments[2].text == "魔王"
    assert segments[2].entry is not None
    assert segments[2].entry.meaning == "Shadow Lord (P5 Override)"
    assert segments[2].entry.source_profile == "persona5"

    assert segments[3].is_glossary is False
    assert segments[3].text == "を倒した！"


def test_delete_term_and_japanese_scope_enforcement(tmp_path: Path) -> None:
    gm = GlossaryManager(tmp_path / "glossaries")
    gm.create_profile("elden_ring", "Elden Ring")
    gm.add_term("elden_ring", "褪せ人", "あせびと", "Tarnished", romaji="asebito")

    assert gm.delete_term("elden_ring", "褪せ人") is True
    assert gm.delete_term("elden_ring", "褪せ人") is False

    with pytest.raises(ValueError):
        gm.create_profile("korean_game", "Korean Game", language="ko")
