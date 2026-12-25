"""Records the calls of a model client without changing the client.

The judge's own files decide its fingerprint: editing them would make its measured accuracy
and its saved replies count for nothing. So it is wrapped here instead.
"""

import io
import json

from app.chat.ollama import Message
from app.evaluation.judge import JudgeModel, OllamaJudge
from app.observability.tracing import record_usage, span


class UsageOpener:
    """Reads the usage fields of each reply and passes the reply on unchanged."""

    def __init__(self, inner: object) -> None:
        self._inner = inner

    def open(self, request: object, timeout: float) -> io.BytesIO:
        with self._inner.open(request, timeout=timeout) as response:
            body = response.read()
        try:
            record_usage(json.loads(body))
        except ValueError:
            pass  # the client reports a broken reply by itself
        return io.BytesIO(body)


def with_usage(client: OllamaJudge) -> OllamaJudge:
    client._opener = UsageOpener(client._opener)
    return client


class TracedJudge:
    """One span for each call of the judge."""

    def __init__(self, inner: JudgeModel) -> None:
        self.name, self._inner = inner.name, inner

    def generate(self, messages: list[Message], schema: dict) -> str:
        with span("llm_generation", model=self.name):
            return self._inner.generate(messages, schema)
