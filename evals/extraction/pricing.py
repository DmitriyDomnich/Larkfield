from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class ModelPrice:
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cache_write_per_mtok: Decimal
    cache_read_per_mtok: Decimal


# Geo and In-region Cross-region Inference
MODEL_PRICES: dict[str, ModelPrice] = {
    "eu.anthropic.claude-sonnet-4-6": ModelPrice(
        input_per_mtok=Decimal("3.30"),
        output_per_mtok=Decimal("16.50"),
        cache_write_per_mtok=Decimal("4.125"),  # 5-minute TTL
        cache_read_per_mtok=Decimal("0.33"),
    ),
}


def model_price(model_id: str) -> ModelPrice:
    try:
        return MODEL_PRICES[model_id]
    except KeyError:
        raise KeyError(f"no price for {model_id}; add it to MODEL_PRICES in {__name__}") from None
