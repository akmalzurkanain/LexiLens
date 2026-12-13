"""Tests for Japanese-scoped NLP analyzer, active-recall masking, and scalable registry."""

from pathlib import Path

import pytest

from glossary_manager import GlossaryManager
from nlp_analyzer import (
    PARTICLE_GRAMMAR_HINTS,
    JapaneseNLPAnalyzer,
    LanguageAnalyzerRegistry,
    UnsupportedLanguageError,
)


def _build_analyzer(tmp_path: Path) -> JapaneseNLPAnalyzer:
    gm = GlossaryManager(tmp_path / "glossaries")
    gm.create_profile("sample_rpg", "Sample RPG")
    gm.add_term(
        "sample_rpg",
        "心の怪盗団",
        "こころのかいとうだん",
        "Phantom Thieves of Hearts",
        romaji="kokoro no kaitoudan",
    )
    gm.add_term(
        "sample_rpg",
        "メギドラオン",
        "めぎどらおん",
        "Megidolaon (almighty skill)",
        romaji="megidoraon",
    )
    return JapaneseNLPAnalyzer(glossary_manager=gm)


def test_language_registry_scoped_to_japanese(tmp_path: Path) -> None:
    assert LanguageAnalyzerRegistry.supported_languages() == ("ja",)
    analyzer = LanguageAnalyzerRegistry.get_analyzer("ja", glossary_manager=GlossaryManager(tmp_path / "g"))
    assert analyzer.get_language_code() == "ja"

    with pytest.raises(UnsupportedLanguageError):
        LanguageAnalyzerRegistry.get_analyzer("es")


def test_tokenization_active_recall_masking_and_glossary_locking(tmp_path: Path) -> None:
    analyzer = _build_analyzer(tmp_path)
    result = analyzer.analyze_sentence(
        "心の怪盗団はメギドラオンで強い敵を倒した！",
        profile_name="sample_rpg",
        reveal_all=False,
    )

    assert result["language"] == "ja"
    assert result["sentence_masked"] is True
    assert result["sentence_hiragana"]
    assert result["sentence_romaji"]
    assert result["sentence_translation"]

    tokens = result["tokens"]
    surfaces = [t["surface"] for t in tokens]
    assert "心の怪盗団" in surfaces
    assert "メギドラオン" in surfaces

    # All non-punctuation tokens must be masked by default (FR-04)
    for tok in tokens:
        if tok["pos"] != "punctuation":
            assert tok["masked"] is True
            assert tok["reading"]
            assert tok["romaji"]
            assert tok["pos_color"]

    # Check katakana loanword detection on メギドラオン and reveal_all=True mode
    revealed = analyzer.analyze_sentence(
        "勇者はステータスを確認した。",
        profile_name="sample_rpg",
        reveal_all=True,
    )
    assert revealed["sentence_masked"] is False
    status_tok = next(t for t in revealed["tokens"] if t["surface"] == "ステータス")
    assert status_tok["masked"] is False
    assert status_tok["is_katakana_loanword"] is True
    assert status_tok["katakana_origin"] == "status"


def test_particle_grammar_hints_complete(tmp_path: Path) -> None:
    required_particles = ["は", "が", "を", "に", "で", "も", "へ", "から", "まで", "の", "と"]
    for p in required_particles:
        assert p in PARTICLE_GRAMMAR_HINTS
        assert PARTICLE_GRAMMAR_HINTS[p]["role"]
        assert PARTICLE_GRAMMAR_HINTS[p]["summary"]

    analyzer = _build_analyzer(tmp_path)
    res = analyzer.analyze_sentence("私は学校へ行く。", profile_name="sample_rpg")
    wa_tok = next(t for t in res["tokens"] if t["surface"] == "は")
    assert wa_tok["pos"] == "particle"
    assert wa_tok["romaji"] == "wa"
    assert wa_tok["grammar_hint"] is not None
    assert wa_tok["grammar_hint"]["role"] == "Topic Marker"

    e_tok = next(t for t in res["tokens"] if t["surface"] == "へ")
    assert e_tok["romaji"] == "e"
    assert e_tok["grammar_hint"]["role"] == "Direction Marker"


def test_pure_python_fallback_tokenizer(tmp_path: Path) -> None:
    gm = GlossaryManager(tmp_path / "glossaries")
    analyzer = JapaneseNLPAnalyzer(glossary_manager=gm, use_fugashi=False)
    assert analyzer._tagger is None

    res = analyzer.analyze_sentence("ピーチィ1体とスターリンクする", profile_name="general")
    surfaces = [t["surface"] for t in res["tokens"]]
    assert "ピーチィ" in surfaces
    assert "1" in surfaces
    assert "体" in surfaces
    assert "と" in surfaces
    assert "スターリンク" in surfaces
    assert "する" in surfaces
    to_tok = next(t for t in res["tokens"] if t["surface"] == "と")
    assert to_tok["pos"] == "particle"
    assert to_tok["grammar_hint"] is not None

