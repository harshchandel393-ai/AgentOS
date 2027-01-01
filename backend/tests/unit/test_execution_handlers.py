import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from app.services.execution_service import handlers


class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    limit: int = 5


@pytest.fixture(autouse=True)
def reset_handlers(monkeypatch):
    monkeypatch.setattr(handlers, "_HANDLERS", {})


async def sample_handler(arguments):
    return {"status": "ok"}


def test_register_handler():
    handlers.register_handler(
        "test.search",
        sample_handler,
        SearchArguments,
    )

    assert "test.search" in handlers.registered_handlers()


def test_get_registered_handler():
    handlers.register_handler(
        "test.search",
        sample_handler,
        SearchArguments,
    )

    registration = handlers.get_handler("test.search")

    assert registration.handler is sample_handler
    assert registration.argument_model is SearchArguments
    assert registration.name == "test.search"


def test_registration_name_is_trimmed():
    handlers.register_handler(
        "  test.search  ",
        sample_handler,
        SearchArguments,
    )

    registration = handlers.get_handler("test.search")

    assert registration.name == "test.search"


def test_unknown_handler_raises_error():
    with pytest.raises(handlers.HandlerNotFoundError):
        handlers.get_handler("unknown.handler")


def test_duplicate_registration_is_rejected():
    handlers.register_handler(
        "test.search",
        sample_handler,
        SearchArguments,
    )

    with pytest.raises(ValueError, match="already registered"):
        handlers.register_handler(
            "test.search",
            sample_handler,
            SearchArguments,
        )


@pytest.mark.parametrize("name", ["", "   "])
def test_blank_handler_name_is_rejected(name):
    with pytest.raises(ValueError, match="must not be blank"):
        handlers.register_handler(
            name,
            sample_handler,
            SearchArguments,
        )


def test_invalid_argument_model_is_rejected():
    with pytest.raises(TypeError, match="Pydantic BaseModel"):
        handlers.register_handler(
            "test.search",
            sample_handler,
            dict,
        )


def test_validate_handler_arguments():
    handlers.register_handler(
        "test.search",
        sample_handler,
        SearchArguments,
    )

    validated = handlers.validate_handler_arguments(
        "test.search",
        {"query": "AgentOS", "limit": 10},
    )

    assert validated == {"query": "AgentOS", "limit": 10}


def test_validate_handler_arguments_applies_defaults():
    handlers.register_handler(
        "test.search",
        sample_handler,
        SearchArguments,
    )

    validated = handlers.validate_handler_arguments(
        "test.search",
        {"query": "AgentOS"},
    )

    assert validated == {"query": "AgentOS", "limit": 5}


def test_validate_handler_arguments_rejects_extra_fields():
    handlers.register_handler(
        "test.search",
        sample_handler,
        SearchArguments,
    )

    with pytest.raises(ValidationError):
        handlers.validate_handler_arguments(
            "test.search",
            {"query": "AgentOS", "unexpected": True},
        )


def test_validate_handler_arguments_rejects_missing_required_fields():
    handlers.register_handler(
        "test.search",
        sample_handler,
        SearchArguments,
    )

    with pytest.raises(ValidationError):
        handlers.validate_handler_arguments(
            "test.search",
            {"limit": 10},
        )


def test_registered_handlers_are_sorted():
    handlers.register_handler(
        "z.handler",
        sample_handler,
        SearchArguments,
    )
    handlers.register_handler(
        "a.handler",
        sample_handler,
        SearchArguments,
    )

    assert handlers.registered_handlers() == (
        "a.handler",
        "z.handler",
    )


def test_synchronous_handler_is_rejected():
    def sync_handler(arguments):
        return {"status": "ok"}

    with pytest.raises(TypeError, match="asynchronous"):
        handlers.register_handler(
            "test.sync",
            sync_handler,
            SearchArguments,
        )


def test_non_callable_handler_is_rejected():
    with pytest.raises(TypeError, match="asynchronous callable"):
        handlers.register_handler(
            "test.notcallable",
            "not-a-callable",
            SearchArguments,
        )


class LooseArguments(BaseModel):
    query: str


def test_argument_model_without_extra_forbid_is_rejected():
    with pytest.raises(ValueError, match="extra='forbid'"):
        handlers.register_handler(
            "test.loose",
            sample_handler,
            LooseArguments,
        )
