"""The single doorway to the LLM: masks PII, forces a Pydantic schema, counts cost."""
import os
import threading

from openai import OpenAI
from pydantic import BaseModel

from src.config import RULES
from src.safety import mask

COST = {"input_tokens": 0, "output_tokens": 0, "usd": 0.0, "unpriced_models": set()}
_client = None
_lock = threading.Lock()  # calls run in parallel threads


def call(system: str, user: str, schema: type[BaseModel], smart: bool = False, model: str | None = None) -> BaseModel:
    """One structured LLM call. `user` (anything from outside: web pages, transcripts) is PII-masked first."""
    global _client
    _client = _client or OpenAI()
    model = model or os.environ["OPENAI_MODEL_SMART" if smart else "OPENAI_MODEL_FAST"]
    resp = _client.responses.parse(
        model=model,
        input=[{"role": "system", "content": system}, {"role": "user", "content": mask(user)}],
        text_format=schema,
    )
    _track(model, resp.usage)
    return resp.output_parsed


def _track(model: str, usage) -> None:
    i, o = usage.input_tokens, usage.output_tokens
    price = RULES["llm_pricing_per_1m"].get(model)
    with _lock:
        COST["input_tokens"] += i
        COST["output_tokens"] += o
        if price:
            COST["usd"] += (i * price[0] + o * price[1]) / 1_000_000
        else:
            COST["unpriced_models"].add(model)
