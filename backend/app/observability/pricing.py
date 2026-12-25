"""What the model calls cost. Local calls have no API bill; paid models need a price file."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.config import get_pricing_path

LOCAL_NOTE = (
    "Local inference has no API bill. Hardware and electricity are not included, so 0 does not "
    "mean free."
)
Price = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class PricingError(Exception):
    pass


class ModelPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_per_million: Price
    output_per_million: Price


class Pricing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] = "USD"
    models: dict[str, ModelPrice] = {}


class Cost(BaseModel):
    billing: Literal["local", "priced", "unknown"]
    amount: float | None  # None if there is no price
    currency: str
    complete: bool  # False if some calls did not report their tokens


def load_pricing(path: Path | None = None) -> Pricing:
    path = path or get_pricing_path()
    if path is None:
        return Pricing()
    try:
        return Pricing.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as error:
        raise PricingError(f"{path.name} is not a valid price file: {type(error).__name__}") from None


def cost_of(
    pricing: Pricing,
    provider: str,
    model: str | None,
    prompt_tokens: int,
    output_tokens: int,
    uncounted_calls: int,
) -> Cost:
    price = pricing.models.get(model or "")
    if price:
        amount = (
            prompt_tokens * price.input_per_million + output_tokens * price.output_per_million
        ) / 1_000_000
        return Cost(
            billing="priced",
            amount=round(amount, 6),
            currency=pricing.currency,
            complete=not uncounted_calls,
        )
    # Ollama also offers models that run on its own paid servers.
    if provider == "ollama" and not (model or "").endswith("cloud"):
        return Cost(billing="local", amount=0, currency=pricing.currency, complete=True)
    return Cost(billing="unknown", amount=None, currency=pricing.currency, complete=False)
