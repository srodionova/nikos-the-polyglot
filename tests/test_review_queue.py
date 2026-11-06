from datetime import datetime, timedelta, timezone

import fsrs

from language_learning_bot.models import Direction, PartOfSpeech, ReviewCard, Word
from language_learning_bot.services.review.queue import build_queue

NOW = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)
LEARN_AHEAD = timedelta(minutes=20)

_ids = iter(range(1, 10_000))


def make_word(lemma: str, added: datetime = NOW - timedelta(days=1)) -> Word:
    word_id = next(_ids)
    word = Word(
        id=word_id, user_id=1, language="el", native_language="en", lemma=lemma,
        part_of_speech=PartOfSpeech.NOUN, translation=lemma, created_at=added,
        forms={}, examples=[],
    )
    word.review_cards = [
        ReviewCard(
            id=next(_ids), word_id=word_id, direction=direction,
            state=fsrs.State.Learning.value, step=0, due=added, last_review=None,
        )
        for direction in (Direction.RECOGNITION, Direction.RECALL)
    ]
    for card in word.review_cards:
        card.word = word
    return word


def recognition(word: Word) -> ReviewCard:
    return word.review_cards[0]


def recall(word: Word) -> ReviewCard:
    return word.review_cards[1]


def reviewed(card: ReviewCard, at: datetime, due: datetime, state: fsrs.State = fsrs.State.Review) -> None:
    card.last_review = at
    card.due = due
    card.state = state.value


def queue_for(*words: Word, new_allowance: int = 20, now: datetime = NOW):
    cards = [card for word in words for card in word.review_cards]
    return build_queue(cards, now, new_allowance, LEARN_AHEAD)


def test_new_word_starts_with_recognition_only():
    word = make_word("σπίτι")

    queue = queue_for(word)

    assert queue.cards == [recognition(word)]


def test_recall_unlocks_the_day_after_recognition():
    word = make_word("σπίτι")
    reviewed(recognition(word), at=NOW - timedelta(hours=1), due=NOW + timedelta(days=3))

    assert queue_for(word).cards == []

    tomorrow = NOW + timedelta(days=1)
    assert queue_for(word, now=tomorrow).cards == [recall(word)]


def test_sibling_reviewed_today_waits_until_tomorrow():
    word = make_word("σπίτι")
    reviewed(recognition(word), at=NOW - timedelta(hours=1), due=NOW + timedelta(days=5))
    reviewed(recall(word), at=NOW - timedelta(days=3), due=NOW - timedelta(hours=2))  # due, but sibling seen today

    queue = queue_for(word)

    assert queue.cards == []
    assert queue.next_available == datetime(2026, 10, 18, tzinfo=timezone.utc)


def test_due_reviews_come_first_ordered_by_due():
    new = make_word("νέο", added=NOW - timedelta(hours=1))
    older, newer = make_word("α"), make_word("β")
    reviewed(recognition(older), at=NOW - timedelta(days=5), due=NOW - timedelta(days=1))
    reviewed(recognition(newer), at=NOW - timedelta(days=5), due=NOW - timedelta(hours=1))
    for word in (older, newer):
        reviewed(recall(word), at=NOW - timedelta(days=5), due=NOW + timedelta(days=10))

    queue = queue_for(new, newer, older)

    assert queue.cards == [recognition(older), recognition(newer), recognition(new)]


def test_new_card_limit():
    words = [make_word(f"λέξη{i}", added=NOW - timedelta(hours=10 - i)) for i in range(5)]

    queue = queue_for(*words, new_allowance=2)

    assert queue.cards == [recognition(words[0]), recognition(words[1])]


def test_no_new_cards_when_limit_reached():
    queue = queue_for(make_word("σπίτι"), new_allowance=0)

    assert queue.cards == []
    assert queue.next_available == datetime(2026, 10, 18, tzinfo=timezone.utc)


def test_learning_card_shown_early_only_when_nothing_else_is_left():
    word = make_word("σπίτι")
    reviewed(recognition(word), at=NOW - timedelta(minutes=1), due=NOW + timedelta(minutes=9), state=fsrs.State.Learning)

    queue = queue_for(word)

    assert queue.cards == [recognition(word)]
    assert queue.early


def test_just_rated_learning_card_waits_behind_other_cards():
    # Regression: a card rated "Again"/"Good" a moment ago must not jump back in front of other words
    rated, other = make_word("πρώτο"), make_word("δεύτερο")
    reviewed(recognition(rated), at=NOW, due=NOW + timedelta(minutes=1), state=fsrs.State.Learning)

    queue = queue_for(rated, other)

    assert queue.cards == [recognition(other)]
    assert not queue.early


def test_due_learning_card_is_a_normal_review():
    word = make_word("σπίτι")
    reviewed(recognition(word), at=NOW - timedelta(minutes=12), due=NOW - timedelta(minutes=2), state=fsrs.State.Learning)

    queue = queue_for(word, make_word("νέο"))

    assert queue.cards[0] == recognition(word)
    assert not queue.early


def test_review_card_is_not_shown_early():
    word = make_word("σπίτι")
    reviewed(recognition(word), at=NOW - timedelta(days=3), due=NOW + timedelta(minutes=9))
    reviewed(recall(word), at=NOW - timedelta(days=3), due=NOW + timedelta(days=9))

    queue = queue_for(word)

    assert queue.cards == []
    assert queue.next_available == NOW + timedelta(minutes=9)


def test_days_follow_the_learners_time_zone():
    from zoneinfo import ZoneInfo

    athens = ZoneInfo("Europe/Athens")  # UTC+3 in October
    word = make_word("σπίτι")
    # Recognition reviewed at 01:00 Athens time, which is still "yesterday" in UTC
    late_night = datetime(2026, 10, 17, 22, 0, tzinfo=timezone.utc)
    reviewed(recognition(word), at=late_night, due=late_night + timedelta(days=5))

    now = datetime(2026, 10, 18, 8, 0, tzinfo=timezone.utc)  # 11:00 Athens, same Athens day
    cards = word.review_cards

    # In UTC the review was "yesterday", so recall would unlock; in Athens it's the same day
    assert build_queue(cards, now, 20, LEARN_AHEAD).cards == [recall(word)]
    athens_queue = build_queue(cards, now, 20, LEARN_AHEAD, tz=athens)
    assert athens_queue.cards == []
    assert athens_queue.next_available == datetime(2026, 10, 19, tzinfo=athens)


# --- forms cards --------------------------------------------------------------------------

def with_forms(word: Word) -> ReviewCard:
    """Give `word` a forms card, due since it was added."""
    card = ReviewCard(
        id=next(_ids), word_id=word.id, direction=Direction.FORMS,
        state=fsrs.State.Learning.value, step=0, due=word.created_at, last_review=None,
    )
    word.review_cards.append(card)
    card.word = word
    return card


def known(word: Word) -> None:
    """Both meaning cards in regular review, last seen days ago, not due."""
    for card in (recognition(word), recall(word)):
        reviewed(card, at=NOW - timedelta(days=3), due=NOW + timedelta(days=10))


def forms_queue(*words: Word, forms_allowance: int = 10, has_forms=lambda card: True, now: datetime = NOW):
    cards = [card for word in words for card in word.review_cards]
    return build_queue(
        cards, now, 20, LEARN_AHEAD, new_forms_allowance=forms_allowance, has_forms=has_forms,
    )


def test_forms_card_waits_until_the_word_is_known():
    word = make_word("γράφω")
    forms = with_forms(word)

    assert forms_queue(word).cards == [recognition(word)]

    reviewed(recognition(word), at=NOW - timedelta(days=3), due=NOW + timedelta(days=10))
    reviewed(recall(word), at=NOW - timedelta(days=3), due=NOW + timedelta(days=10), state=fsrs.State.Learning)
    assert forms_queue(word).cards == []

    known(word)
    assert forms_queue(word).cards == [forms]


def test_forms_card_only_for_words_with_forms():
    word = make_word("εδώ")
    with_forms(word)
    known(word)

    queue = forms_queue(word, has_forms=lambda card: False)

    assert queue.cards == []
    assert queue.next_available == NOW + timedelta(days=10)  # only the meaning cards come back


def test_new_forms_have_their_own_daily_limit_after_new_words():
    old = [make_word(f"παλιό{n}", added=NOW - timedelta(days=5)) for n in range(3)]
    forms = [with_forms(word) for word in old]
    for word in old:
        known(word)
    fresh = make_word("καινούργιο")

    queue = forms_queue(*old, fresh, forms_allowance=2)

    assert queue.cards == [recognition(fresh), *forms[:2]]

    queue = forms_queue(*old, fresh, forms_allowance=0)
    assert queue.cards == [recognition(fresh)]


def test_forms_and_meaning_not_on_the_same_day():
    word = make_word("γράφω")
    forms = with_forms(word)
    known(word)
    reviewed(recall(word), at=NOW - timedelta(hours=1), due=NOW + timedelta(days=10))

    assert forms_queue(word).cards == []

    reviewed(forms, at=NOW - timedelta(hours=1), due=NOW + timedelta(days=4))
    reviewed(recall(word), at=NOW - timedelta(days=3), due=NOW - timedelta(hours=2))
    assert forms_queue(word).cards == []  # recall is due, but the forms question showed the word today
