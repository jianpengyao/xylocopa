"""Parameters of the small OpenAI calls: titles, hints, names, translation, voice."""

import re

from config import OPENAI_QUICK_MODEL


def without_emoji(title: str | None, emoji: str | None) -> str | None:
    """A short title without the emoji that belongs before it: models may write it twice."""
    if not title or not emoji:
        return title
    return title.removeprefix(emoji.rstrip("\ufe0f")).lstrip("\ufe0f ")


def quick_params(max_tokens: int, temperature: float, model: str = "") -> dict:
    """Model, length limit and temperature of one chat completion.

    OpenAI's models after gpt-4.1 can think before they answer. Their limit is
    max_completion_tokens, which counts the thinking too, and they may refuse
    a temperature. With effort "none" they answer at once, as gpt-4o-mini does,
    but gpt-5, the o models and the larger gpt-6 models refuse that. Any other
    name, such as that of a model behind OPENAI_BASE_URL, gets the parameters
    that all servers know.
    """
    model = model or OPENAI_QUICK_MODEL
    if not re.match(r"gpt-([5-9]|1\d)|o\d", model):
        return {"model": model, "max_tokens": max_tokens, "temperature": temperature}
    effort = "none" if re.match(r"gpt-(5\.\d|6-luna)", model) else "low"
    return {"model": model, "max_completion_tokens": max_tokens + 1000, "reasoning_effort": effort}
