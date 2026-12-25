import json
import urllib.error
import urllib.request
from typing import Protocol

from app.config import OllamaSettings
from app.observability.tracing import record_usage

Message = dict[str, str]


class LanguageModelError(Exception):
    """The model could not be used. The message is safe to show to the user."""


class LanguageModelTimeout(LanguageModelError):
    pass


class LanguageModel(Protocol):
    name: str

    def generate(self, messages: list[Message], schema: dict) -> str:
        """Return the raw reply, which should be JSON matching the schema."""


class OllamaClient:
    def __init__(self, settings: OllamaSettings) -> None:
        self.name = settings.model
        self._settings = settings
        # Ignore proxy variables: the server is local.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def generate(self, messages: list[Message], schema: dict) -> str:
        url = f"{self._settings.base_url}/api/chat"
        body = {
            "model": self.name,
            "messages": messages,
            "format": schema,
            "stream": False,
            "options": {"temperature": 0, "seed": 0, "num_ctx": 8192, "num_predict": 1200},
        }
        request = urllib.request.Request(
            url, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        try:
            with self._opener.open(request, timeout=self._settings.timeout_seconds) as response:
                reply = json.load(response)
            record_usage(reply)
            return reply["message"]["content"]
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise LanguageModelError(
                    f"Ollama no tiene el modelo {self.name!r}. Descargalo con: "
                    f"ollama pull {self.name}"
                ) from error
            raise LanguageModelError(f"Ollama respondió con el error {error.code}.") from error
        except TimeoutError as error:
            raise self._timeout() from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise self._timeout() from error
            raise LanguageModelError(
                "No se pudo conectar con Ollama. Verificá que esté en ejecución "
                "y que CAR_OLLAMA_URL sea correcta."
            ) from error
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise LanguageModelError("Ollama devolvió una respuesta inválida.") from error

    def _timeout(self) -> LanguageModelTimeout:
        return LanguageModelTimeout(
            f"El modelo no respondió en {self._settings.timeout_seconds:g} segundos."
        )
