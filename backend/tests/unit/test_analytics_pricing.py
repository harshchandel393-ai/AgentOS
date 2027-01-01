"""Unit tests for the analytics model price table (Blueprint §12.2)."""

from datetime import date
from decimal import Decimal

from app.services.analytics_service.pricing import (
    DEFAULT_PRICE_TABLE,
    ModelPrice,
    PriceTable,
    estimate_cost,
)


def priced_table() -> PriceTable:
    return PriceTable(
        source="test.price_table",
        version="v1",
        effective_date=date(2027, 1, 1),
        currency="USD",
        prices={
            "gpt-test": ModelPrice(
                model="gpt-test",
                input_per_1k=Decimal("0.01"),
                output_per_1k=Decimal("0.03"),
            )
        },
    )


def test_default_price_table_is_empty():
    """AgentOS ships no invented vendor prices."""

    assert DEFAULT_PRICE_TABLE.prices == {}
    assert estimate_cost(
        model="anything",
        input_tokens=100,
        output_tokens=100,
    ) is None


def test_unknown_model_has_no_estimate():
    assert (
        estimate_cost(
            model="unknown-model",
            input_tokens=1_000,
            output_tokens=1_000,
            price_table=priced_table(),
        )
        is None
    )


def test_missing_model_has_no_estimate():
    assert (
        estimate_cost(
            model=None,
            input_tokens=1_000,
            output_tokens=1_000,
            price_table=priced_table(),
        )
        is None
    )


def test_no_tokens_has_no_estimate():
    """No token data at all must not be reported as a zero cost."""

    assert (
        estimate_cost(
            model="gpt-test",
            input_tokens=None,
            output_tokens=None,
            price_table=priced_table(),
        )
        is None
    )


def test_estimate_combines_input_and_output_tokens():
    estimate = estimate_cost(
        model="gpt-test",
        input_tokens=2_000,
        output_tokens=1_000,
        price_table=priced_table(),
    )

    assert estimate is not None
    # 2000/1000 * 0.01 + 1000/1000 * 0.03 = 0.02 + 0.03 = 0.05
    assert estimate.amount == Decimal("0.050000")
    assert estimate.currency == "USD"
    assert estimate.source == "test.price_table"
    assert estimate.version == "v1"


def test_estimate_only_input_tokens():
    estimate = estimate_cost(
        model="gpt-test",
        input_tokens=1_500,
        output_tokens=None,
        price_table=priced_table(),
    )

    assert estimate is not None
    assert estimate.amount == Decimal("0.015000")


def test_estimate_is_quantized():
    estimate = estimate_cost(
        model="gpt-test",
        input_tokens=1,
        output_tokens=0,
        price_table=priced_table(),
    )

    assert estimate is not None
    assert estimate.amount == Decimal("0.000010")


def test_price_for_returns_none_without_model():
    assert priced_table().price_for(None) is None
