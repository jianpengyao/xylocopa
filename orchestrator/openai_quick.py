"""Parameters of the small OpenAI calls: titles, hints, names, translation, voice."""

from config import OPENAI_QUICK_MODEL


def quick_params(max_tokens: int, temperature: float, model: str = "") -> dict:
    """Model, length limit and temperature of one chat completion.

    The models after gpt-4.1 can think before they answer. Their limit is
    max_completion_tokens, which counts the thinking too, and they may refuse
    a temperature. With effort "none" they answer at once, as gpt-4o-mini does.
    """
    model = model or OPENAI_QUICK_MODEL
    if model.startswith("gpt-4"):
        return {"model": model, "max_tokens": max_tokens, "temperature": temperature}
    return {"model": model, "max_completion_tokens": max_tokens + 1000, "reasoning_effort": "none"}
