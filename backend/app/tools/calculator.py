"""A safe arithmetic calculator tool.

The calculator deliberately never uses ``eval`` and never executes
model-supplied code. The expression is parsed into an abstract syntax tree and
walked over a small allowlist of arithmetic node types, with hard bounds on
expression length, tree size and exponent magnitude.
"""

import ast
import math
import operator
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, Field

from app.services.execution_service.handlers import register_handler
from app.tools.errors import ToolInputError

HANDLER_NAME = "calculator"

MAX_EXPRESSION_LENGTH = 500
MAX_TREE_DEPTH = 64
MAX_ABSOLUTE_EXPONENT = 1_000

_BINARY_OPERATORS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPERATORS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
}


class CalculatorInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    expression: str = Field(min_length=1, max_length=MAX_EXPRESSION_LENGTH)


class CalculatorOutput(BaseModel):
    expression: str
    result: float


def _evaluate(node: ast.AST, depth: int) -> float:
    if depth > MAX_TREE_DEPTH:
        raise ToolInputError("The expression is too complex.")

    if isinstance(node, ast.Expression):
        return _evaluate(node.body, depth + 1)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(
            node.value, (int, float)
        ):
            raise ToolInputError("Only numeric literals are supported.")

        try:
            return float(node.value)
        except OverflowError as exc:
            raise ToolInputError("A numeric literal is out of range.") from exc

    if isinstance(node, ast.Name):
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]

        raise ToolInputError("Unknown identifier in the expression.")

    if isinstance(node, ast.UnaryOp):
        unary = _UNARY_OPERATORS.get(type(node.op))

        if unary is None:
            raise ToolInputError("Unsupported unary operator.")

        return unary(_evaluate(node.operand, depth + 1))

    if isinstance(node, ast.BinOp):
        binary = _BINARY_OPERATORS.get(type(node.op))

        if binary is None:
            raise ToolInputError("Unsupported operator.")

        left = _evaluate(node.left, depth + 1)
        right = _evaluate(node.right, depth + 1)

        if isinstance(node.op, ast.Pow) and abs(right) > MAX_ABSOLUTE_EXPONENT:
            raise ToolInputError("The exponent is out of range.")

        try:
            return float(binary(left, right))
        except (OverflowError, ValueError, ZeroDivisionError) as exc:
            raise ToolInputError(
                "The expression could not be evaluated."
            ) from exc

    raise ToolInputError("Unsupported expression element.")


def evaluate_expression(expression: str) -> float:
    """Evaluate a bounded arithmetic expression without executing code."""

    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ToolInputError(
            "The expression is not valid arithmetic."
        ) from exc

    result = _evaluate(tree, 0)

    if not math.isfinite(result):
        raise ToolInputError("The result is not a finite number.")

    return result


async def calculator_handler(arguments: dict) -> dict:
    payload = CalculatorInput.model_validate(arguments)
    result = evaluate_expression(payload.expression)

    return CalculatorOutput(
        expression=payload.expression,
        result=result,
    ).model_dump(mode="json")


def register() -> None:
    register_handler(HANDLER_NAME, calculator_handler, CalculatorInput)
