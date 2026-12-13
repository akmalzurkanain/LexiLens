"""Tests for Vocabulary Bank CSV persistence, SM-2 quiz scheduler, and Anki CSV export."""

import csv
import io
from pathlib import Path

from quiz_manager import QuizManager, compute_sm2


def test_vocab_save_filter_and_anki_export(tmp_path: Path) -> None:
    qm = QuizManager(tmp_path / "saved_vocab.csv")

    w1 = qm.save_word(
        surface="怪盗団",
        base_form="怪盗団",
        reading="かいとうだん",
        romaji="kaitoudan",
        meaning="Phantom Thieves",
        source_sentence="怪盗団が現れた！",
        game_profile="persona5",
        pos="glossary",
    )
    w2 = qm.save_word(
        surface="冒険者",
        base_form="冒険者",
        reading="ぼうけんしゃ",
        romaji="boukensha",
        meaning="adventurer",
        source_sentence="冒険者は宿屋で休んだ。",
        game_profile="general",
        pos="noun",
    )

    assert len(qm.get_vocab()) == 2
    assert len(qm.get_vocab(profile="persona5")) == 1
    assert qm.get_vocab(search="冒険")[0]["id"] == w2["id"]

    anki_csv = qm.export_anki_csv(profile="persona5")
    rows = list(csv.DictReader(io.StringIO(anki_csv)))
    assert len(rows) == 1
    assert rows[0]["Front"] == "怪盗団"
    assert "lexilens::persona5" in rows[0]["Tags"]
    assert rows[0]["SourceSentence"] == "怪盗団が現れた！"

    assert qm.delete_word(w1["id"]) is True
    assert len(qm.get_vocab()) == 1


def test_sm2_algorithm_and_review_updates(tmp_path: Path) -> None:
    reps, interval, ef = compute_sm2(0, 0, 2.5, quality=4)
    assert (reps, interval, ef) == (1, 1, 2.5)

    reps, interval, ef = compute_sm2(reps, interval, ef, quality=4)
    assert (reps, interval, ef) == (2, 6, 2.5)

    reps, interval, ef = compute_sm2(reps, interval, ef, quality=5)
    assert reps == 3
    assert interval == 16
    assert ef == 2.6

    # Failing resets repetitions and keeps ease factor >= 1.3
    reps, interval, ef = compute_sm2(reps, interval, 1.4, quality=0)
    assert reps == 0
    assert interval == 0
    assert ef == 1.3

    qm = QuizManager(tmp_path / "saved_vocab.csv")
    saved = qm.save_word(
        surface="敵",
        base_form="敵",
        reading="てき",
        romaji="teki",
        meaning="enemy",
        source_sentence="強い敵だ！",
        game_profile="sample_rpg",
    )
    updated = qm.record_review(saved["id"], quality=5)
    assert updated["repetitions"] == 1
    assert updated["interval"] == 4
    assert updated["is_due"] is False
