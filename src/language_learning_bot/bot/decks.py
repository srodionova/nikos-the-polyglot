"""Language settings associated with an in-memory card preview."""

from language_learning_bot.models.user import User

_REVISION_KEY = "deck_revision"
type DeckSnapshot = tuple[str | None, str | None, int]


def deck_snapshot(user: User, user_data: dict) -> DeckSnapshot:
    return user.study_language, user.native_language, user_data.get(_REVISION_KEY, 0)


def deck_changed(user_data: dict) -> None:
    user_data[_REVISION_KEY] = user_data.get(_REVISION_KEY, 0) + 1


def same_deck_revision(snapshot: DeckSnapshot, user_data: dict) -> bool:
    return snapshot[2] == user_data.get(_REVISION_KEY, 0)
