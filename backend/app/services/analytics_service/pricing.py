"""The operator-maintained model price table (Blueprint §12.2).

The Blueprint is explicit that cost is *always* an estimate: *"tokens
multiplied by a price table you maintain with an effective date. Leave it
empty when the price is unknown."* This module is that price table.

It ships deliberately **empty**. AgentOS does not invent vendor pricing, so
until an operator records the real per-model prices for their provider, no
cost is ever reported. An estimate is only produced for a model that has an
explicit entry, and every estimate carries its provenance — the table
:attr:`PriceTable.source`, :attr:`PriceTable.version`,
:attr:`PriceTable.effective_date` and :attr:`PriceTable.currency` — so a figure
can always be traced back to the price table it came from.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

#: Number of decimal places retained on an estimate (matches the
#: ``numeric(12, 6)`` column on ``agent_metrics``).
COST_QUANTUM = Decimal("0.000001")

_TOKENS_PER_PRICE_UNIT = Decimal(1000)


@dataclass(frozen=True)
class ModelPrice:
    """The unit price of one model, per 1000 tokens."""

    model: str
    input_per_1k: Decimal
    output_per_1k: Decimal


@dataclass(frozen=True)
class PriceTable:
    """A versioned, effective-dated set of model prices in one currency."""

    source: str
    version: str
    effective_date: date
    currency: str
    prices: Mapping[str, ModelPrice] = field(default_factory=dict)

    def price_for(self, model: str | None) -> ModelPrice | None:
        if model is None:
            return None
        return self.prices.get(model)


#: The price table AgentOS ships with. Intentionally empty: no vendor price is
#: fabricated. Operators populate :attr:`PriceTable.prices` (or pass their own
#: :class:`PriceTable`) to enable cost reporting.
DEFAULT_PRICE_TABLE = PriceTable(
    source="agentos.operator_price_table",
    version="2027-01-02",
    effective_date=date(2027, 1, 2),
    currency="USD",
)


@dataclass(frozen=True)
class CostEstimate:
    """A cost estimate together with the provenance of the price used."""

    amount: Decimal
    currency: str
    source: str
    version: str


def estimate_cost(
    *,
    model: str | None,
    input_tokens: int | None,
    output_tokens: int | None,
    price_table: PriceTable = DEFAULT_PRICE_TABLE,
) -> CostEstimate | None:
    """Estimate cost for one model's token usage.

    Returns ``None`` — never a fabricated ``0`` — when anything needed for the
    estimate is unknown: an unknown model, a missing price, or no token data at
    all.
    """

    if input_tokens is None and output_tokens is None:
        return None

    price = price_table.price_for(model)

    if price is None:
        return None

    amount = Decimal(0)

    if input_tokens is not None:
        amount += (
            Decimal(input_tokens) * price.input_per_1k / _TOKENS_PER_PRICE_UNIT
        )

    if output_tokens is not None:
        amount += (
            Decimal(output_tokens)
            * price.output_per_1k
            / _TOKENS_PER_PRICE_UNIT
        )

    return CostEstimate(
        amount=amount.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP),
        currency=price_table.currency,
        source=price_table.source,
        version=price_table.version,
    )
