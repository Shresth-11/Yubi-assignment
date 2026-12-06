"""Error types raised by the engine.

Every user-facing failure is a ``BondInputError`` (bad term sheet or quote) or a
``SolverError`` (the numbers are valid but no answer exists in the supported
range). The API layer maps both to HTTP 400/422 with the message intact, so the
messages are written for the person who typed the input.
"""


class BondInputError(ValueError):
    """Invalid term sheet, market data or quote."""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.field = field

    def to_dict(self) -> dict:
        return {"field": self.field, "message": str(self)}


class SolverError(ArithmeticError):
    """A root-finder could not produce an answer inside its bounds."""
