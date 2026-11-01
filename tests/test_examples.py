import bz2

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.models.word import PartOfSpeech, Word
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services import examples as examples_module
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.dictionary.sentences import SentenceIndex, build_sentences
from language_learning_bot.services.examples import ExampleFinder, ExamplesResponse


def write_tsv(path, rows):
    with bz2.open(path, "wt", encoding="utf-8") as file:
        for row in rows:
            file.write("\t".join(row) + "\n")
    return path


@pytest.fixture(scope="module")
def index(tmp_path_factory) -> SentenceIndex:
    directory = tmp_path_factory.mktemp("sentences")
    study = write_tsv(directory / "ell.tsv.bz2", [
        ("1", "ell", "Έγραψα ένα γράμμα στη μητέρα μου."),
        ("2", "ell", "Γράφω."),                                                 # too short
        ("3", "ell", "Γράφω ένα πολύ πολύ πολύ πολύ πολύ πολύ πολύ πολύ μεγάλο βιβλίο τώρα."),  # too long
        ("4", "ell", "Εδώ δεν έχει μετάφραση καμία πρόταση."),                  # no translation
        ("5", "ell", "Η θάλασσα είναι ζεστή σήμερα το πρωί."),
    ])
    translations = write_tsv(directory / "eng.tsv.bz2", [
        ("11", "eng", "I wrote a letter to my mother."),
        ("12", "eng", "I write."),
        ("13", "eng", "I am writing a very big book."),
        ("15", "eng", "The sea is warm this morning."),
    ])
    links = write_tsv(directory / "links.tsv.bz2", [("1", "11"), ("2", "12"), ("3", "13"), ("5", "15"), ("5", "11")])
    output = directory / "sentences.sqlite3"

    assert build_sentences(study, translations, links, output) == 2
    return SentenceIndex(output)


def test_finds_sentences_by_any_form_and_keeps_the_written_form(index):
    [example] = index.find({"γράφω", "έγραψα"})

    assert example.text == "Έγραψα ένα γράμμα στη μητέρα μου."
    assert example.translation == "I wrote a letter to my mother."
    assert example.word_form == "Έγραψα"  # as written, so fill-the-gap can blank it out


def test_exact_spelling_only(index):
    assert index.find({"γραφω"}) == []
    assert index.find(set()) == []


class FakeStore:
    def word_forms(self, lemma, part_of_speech):
        return {"θάλασσας"}


class FakeAi:
    def __init__(self, skip=(), error=False):
        self.skip = skip
        self.error = error
        self.calls = []

    async def examples(self, words, language, native):
        self.calls.append([word.lemma for word in words])
        if self.error:
            raise CardGenerationError("timed out")
        return ExamplesResponse(words=[
            {"id": word.id, "examples": [{"text": f"With {word.lemma}.", "translation": "Tr.", "word_form": word.lemma}]}
            for word in words if word.lemma not in self.skip
        ])


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(examples_module, "SessionLocal", maker)
    async with maker() as session:
        user = await UserRepository(session).create(1, "tester", "Test")
        repo = WordRepository(session)
        existing = [{"text": "Mine.", "translation": "Mine.", "word_form": "Mine"}]
        for lemma, words_examples in [("φίλος", existing), ("θάλασσα", None), ("άγνωστος", None)]:
            await repo.create(
                user_id=user.id, language="el", native_language="en", lemma=lemma,
                part_of_speech=PartOfSpeech.NOUN, translation="meaning", examples=words_examples,
            )
    return maker


async def saved(maker) -> dict[str, Word]:
    async with maker() as session:
        return {word.lemma: word for word in (await session.execute(select(Word))).scalars()}


async def test_tatoeba_first_then_the_ai(sessionmaker, index):
    ai = FakeAi()
    finder = ExampleFinder({"el": index}, {"el": FakeStore()}, ai)

    assert await finder.fill_next_batch() == 3
    assert await finder.fill_next_batch() == 0

    words = await saved(sessionmaker)
    assert words["θάλασσα"].examples[0]["text"] == "Η θάλασσα είναι ζεστή σήμερα το πρωί."
    assert words["άγνωστος"].examples[0]["text"] == "With άγνωστος."
    assert words["φίλος"].examples[0]["text"] == "Mine."  # left alone
    assert ai.calls == [["άγνωστος"]]


async def test_a_word_the_ai_skipped_is_not_asked_again(sessionmaker, index):
    ai = FakeAi(skip={"άγνωστος"})
    finder = ExampleFinder({"el": index}, {"el": FakeStore()}, ai)

    await finder.fill_next_batch()
    await finder.fill_next_batch()

    assert ai.calls == [["άγνωστος"]]
    assert (await saved(sessionmaker))["άγνωστος"].examples == []


async def test_ai_failure_keeps_the_word_for_the_next_run(sessionmaker, index):
    finder = ExampleFinder({"el": index}, {"el": FakeStore()}, FakeAi(error=True))

    assert await finder.fill_next_batch() == 2  # φίλος and θάλασσα are done

    assert not (await saved(sessionmaker))["άγνωστος"].examples_checked
    finder.ai = FakeAi()
    assert await finder.fill_next_batch() == 1


async def test_without_sentences_or_ai_nothing_blocks_the_queue(sessionmaker):
    finder = ExampleFinder({}, {}, None)

    assert await finder.fill_next_batch() == 3
    assert (await saved(sessionmaker))["θάλασσα"].examples == []
