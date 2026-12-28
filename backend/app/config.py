import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = REPO_ROOT / "data" / "local" / "car_comparison.db"
# The assistant's own model: it found more planted errors than mistral. See docs/llm-judge.md.
DEFAULT_JUDGE_MODEL = "qwen2.5:7b"
SPECS_DIR = REPO_ROOT / "data" / "raw" / "specifications"


def get_db_path() -> Path:
    """Database location; override with the CAR_DB_PATH environment variable."""
    override = os.environ.get("CAR_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


def get_traces_path(db_path: Path) -> Path:
    """Traces and feedback sit next to the evidence database, unless CAR_TRACES_PATH says where."""
    override = os.environ.get("CAR_TRACES_PATH")
    return Path(override) if override else db_path.with_name("observability.db")


def get_claims_path(db_path: Path) -> Path:
    """Values read by the research, next to the evidence database. See docs/market-research.md."""
    return db_path.with_name("research_claims.db")


def get_pricing_path() -> Path | None:
    """Optional prices of paid models. See docs/observability.md."""
    override = os.environ.get("CAR_PRICING_FILE")
    return Path(override) if override else None


@dataclass(frozen=True)
class OllamaSettings:
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5:7b"
    timeout_seconds: float = 90.0  # per model call; the first one also loads the model


def _ollama_settings(prefix: str, default: OllamaSettings) -> OllamaSettings:
    base_url = os.environ.get(f"{prefix}_URL", default.base_url).rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        raise ValueError(f"{prefix}_URL must start with http:// or https://")
    timeout = float(os.environ.get(f"{prefix}_TIMEOUT", default.timeout_seconds))
    if timeout <= 0:
        raise ValueError(f"{prefix}_TIMEOUT must be positive")
    return OllamaSettings(base_url, os.environ.get(f"{prefix}_MODEL", default.model), timeout)


def get_ollama_settings() -> OllamaSettings:
    """The assistant. Override with CAR_OLLAMA_URL, CAR_OLLAMA_MODEL and CAR_OLLAMA_TIMEOUT."""
    return _ollama_settings("CAR_OLLAMA", OllamaSettings())


def get_judge_settings() -> OllamaSettings:
    """The evaluation judge. Override with CAR_JUDGE_URL, CAR_JUDGE_MODEL and CAR_JUDGE_TIMEOUT."""
    server = get_ollama_settings().base_url
    return _ollama_settings("CAR_JUDGE", OllamaSettings(server, DEFAULT_JUDGE_MODEL, 120.0))
