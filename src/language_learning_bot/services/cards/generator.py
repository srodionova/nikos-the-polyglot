"""Card generation with the configured text backend."""

import asyncio
import json
import os
import shutil
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, ValidationError

from language_learning_bot.config import settings
from language_learning_bot.languages.base import LanguageProfile, NativeLanguage
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.cards.openai_api import APIRequestError, generation_slot, request_json

class CardGenerationError(Exception):
    """Generation failed for a technical reason (CLI error, timeout, bad output)."""

    def __init__(self, message: str = "", *, message_key: str | None = None):
        super().__init__(message)
        self.message_key = message_key


@dataclass
class Lookup:
    cards: list[CardData]       # best match first; several when the input is ambiguous
    notice: str | None = None   # shown above the preview, not saved with the card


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


class CodexCardGenerator:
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

        response = await ask_structured(
            system_prompt=language.system_prompt(native),
            prompt=_build_prompt(text, previous, feedback),
            response_model=language.response_model,
            model=self.model,
            effort=self.effort,
            timeout_seconds=self.timeout_seconds,
            label="card",
        )

        # Raises InvalidInput for non-words
        return Lookup([language.to_card(response)])


async def ask_structured[T: BaseModel](
    system_prompt: str,
    prompt: str,
    response_model: type[T],
    model: str = settings.card_model,
    effort: str = settings.card_effort,
    timeout_seconds: float = settings.card_timeout_seconds,
    label: str = "response",
) -> T:
    """Request and validate one structured response."""
    backend = settings.ai_backend
    try:
        async with asyncio.timeout(timeout_seconds):
            schema = _strict_schema(response_model)
            async with generation_slot(system_prompt, prompt):
                if backend == "openai":
                    output = await request_json(system_prompt, prompt, schema, model, effort)
                elif backend == "codex":
                    output = await _run_codex(system_prompt, prompt, schema, model, effort)
                else:
                    raise CardGenerationError(f"Unknown AI backend: {backend}")
        return response_model.model_validate_json(output)
    except APIRequestError as error:
        raise CardGenerationError(str(error), message_key=error.message_key) from None
    except sqlite3.Error:
        raise CardGenerationError("Could not check the AI usage quota") from None
    except TimeoutError as error:
        raise CardGenerationError(f"AI took too long for the {label}") from error
    except FileNotFoundError as error:
        raise CardGenerationError(
            "Codex CLI was not found. Set CODEX_EXECUTABLE to its absolute path or install it on PATH."
        ) from error
    except OSError as error:
        raise CardGenerationError(f"Could not run Codex for the {label}: {error}") from error
    except ValidationError as error:
        raise CardGenerationError(f"AI returned the {label} in an unexpected shape") from error


def _strict_schema(response_model: type[BaseModel]) -> dict:
    schema = response_model.model_json_schema()
    pending = [schema]
    while pending:
        node = pending.pop()
        node.pop("default", None)
        if node.get("type") == "object":
            properties = node.get("properties", {})
            node["additionalProperties"] = False
            node["required"] = list(properties)
            pending.extend(properties.values())
        pending.extend(node.get("$defs", {}).values())
        pending.extend(node.get("anyOf", []))
        if "items" in node:
            pending.append(node["items"])
    return schema


async def _run_codex(system_prompt: str, prompt: str, schema: dict, model: str, effort: str) -> str:
    executable = settings.codex_executable or shutil.which("codex")
    if not executable:
        bundled = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")
        if not bundled.is_file() or not os.access(bundled, os.X_OK):
            raise FileNotFoundError("codex")
        executable = str(bundled)
    # Resolve paths before changing the subprocess working directory.
    executable = str(Path(executable).expanduser().absolute())

    # Start outside the bot project and inherit only what the CLI needs for its login and runtime.
    env = {name: os.environ[name] for name in ("PATH", "HOME", "CODEX_HOME", "USER", "SHELL", "TMPDIR", "LANG")
           if name in os.environ}
    instructions = f"{system_prompt}\n\nReturn only the requested structured result. Do not use tools."
    with TemporaryDirectory(prefix="language-bot-codex-") as workdir:
        schema_path = Path(workdir) / "schema.json"
        schema_path.write_text(json.dumps(schema), encoding="utf-8")
        process = await asyncio.create_subprocess_exec(
            executable, "--ask-for-approval", "never", "exec",
            "--ignore-user-config", "--ignore-rules", "--ephemeral",
            "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never",
            "--disable", "shell_tool", "--disable", "unified_exec",
            "--disable", "hooks", "--disable", "shell_snapshot",
            "-c", 'web_search="disabled"',
            "-c", f"developer_instructions={json.dumps(instructions, ensure_ascii=False)}",
            "-c", f"model_reasoning_effort={json.dumps(effort)}",
            "--model", model, "--output-schema", str(schema_path), "-",
            cwd=workdir,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            output, diagnostics = await process.communicate(prompt.encode())
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.communicate()
        if process.returncode != 0:
            # Codex echoes its input to stderr. Keep only its error lines.
            errors = [
                line for line in diagnostics.decode(errors="replace").splitlines()
                if line.startswith(("ERROR:", "Error:"))
            ]
            detail = errors[-1] if errors else f"exit code {process.returncode}"
            raise CardGenerationError(f"Codex failed: {detail}")
    return output.decode(encoding="utf-8", errors="replace")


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
