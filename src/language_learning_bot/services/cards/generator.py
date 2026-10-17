"""Card generation with the Claude Agent SDK."""

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKError, ResultMessage, query
from pydantic import ValidationError

from language_learning_bot.config import settings
from language_learning_bot.languages.base import LanguageProfile, NativeLanguage
from language_learning_bot.services.cards.models import CardData

logger = logging.getLogger(__name__)


class CardGenerationError(Exception):
    """Generation failed for a technical reason (CLI missing, timeout, bad output)."""


@dataclass
class Lookup:
    cards: list[CardData]       # best match first; several when the input is ambiguous
    notice: str | None = None   # shown above the preview, not saved with the card
    closest_match: bool = False  # cards are a guess for a typo, not the word as typed


class CardGenerator(Protocol):
    # True: ✏️ Edit sends a free-text correction to the generator.
    # False: ✏️ Edit lets the user replace the translation by hand.
    supports_feedback: bool
    # Whether 🔄 Regenerate can produce a different card for the same input
    supports_regenerate: bool
    # False: "not found" only means this source lacks the word, so it's worth
    # remembering (/missing) to describe later with a source that can
    can_describe_unknown_words: bool

    async def generate(
        self,
        text: str,
        language: LanguageProfile,
        native: NativeLanguage,
        previous: CardData | None = None,
        feedback: str | None = None,
    ) -> Lookup:
        """Build cards for `text`, best match first (several when the input is ambiguous).
        With `previous` + `feedback`, revise that card instead.

        Raises InvalidInput if the text can't be turned into a card,
        CardGenerationError on technical failure.
        """


class AgentSdkCardGenerator:
    supports_feedback = True
    supports_regenerate = True
    can_describe_unknown_words = True

    def __init__(
        self,
        model: str = settings.card_model,
        effort: str = settings.card_effort,
        timeout_seconds: float = settings.card_timeout_seconds,
    ):
        self.model = model
        self.effort = effort
        self.timeout_seconds = timeout_seconds

    async def generate(
        self,
        text: str,
        language: LanguageProfile,
        native: NativeLanguage,
        previous: CardData | None = None,
        feedback: str | None = None,
    ) -> Lookup:

        response_model = language.response_model

        options = ClaudeAgentOptions(
            system_prompt=language.system_prompt(native),
            model=self.model,
            effort=self.effort,
            # A pure text-in/JSON-out job: no built-in tools, and don't load
            # CLAUDE.md or settings from the machine the bot runs on
            tools=[],
            setting_sources=[],
            max_turns=3,
            output_format={
                "type": "json_schema",
                "schema": response_model.model_json_schema(),
            },
        )

        try:
            async with asyncio.timeout(self.timeout_seconds):
                result = await self._run(_build_prompt(text, previous, feedback), options)
        except TimeoutError as error:
            raise CardGenerationError("Card generation timed out") from error
        except ClaudeSDKError as error:
            raise CardGenerationError(f"Claude Agent SDK error: {error}") from error

        if result.is_error or result.structured_output is None:
            logger.error("Card generation failed: subtype=%s errors=%s", result.subtype, result.errors)
            raise CardGenerationError(f"Claude returned no card ({result.subtype})")

        logger.info(
            "Generated card for %r in %.1fs, cost $%.4f",
            text, result.duration_ms / 1000, result.total_cost_usd or 0,
        )

        try:
            response = response_model.model_validate(result.structured_output)
        except ValidationError as error:
            raise CardGenerationError("Claude returned a card in an unexpected shape") from error

        # Raises InvalidInput for non-words
        return Lookup([language.to_card(response)])

    @staticmethod
    async def _run(prompt: str, options: ClaudeAgentOptions) -> ResultMessage:
        result = None

        async for message in query(prompt=prompt, options=options):
            if isinstance(message, ResultMessage):
                result = message

        if result is None:
            raise CardGenerationError("Claude Agent SDK finished without a result")

        return result


def _build_prompt(
    text: str,
    previous: CardData | None,
    feedback: str | None,
) -> str:

    if previous is None or feedback is None:
        return f"Input: {text}"

    return (
        f"Input: {text}\n\n"
        f"You already made this card:\n{previous.model_dump_json(indent=2)}\n\n"
        f"The learner asked for this change:\n{feedback}\n\n"
        "Return the complete corrected card. Keep everything the learner didn't ask to change."
    )
