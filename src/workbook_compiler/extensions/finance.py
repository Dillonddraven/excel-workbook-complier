"""Opt-in statement vocabulary. Monetary amounts retain their source scale."""

from ..schema import Field, Schema

STATEMENT = Schema(
    "statement",
    "1",
    (
        Field("line_item", "text", ("Account", "Description"), unique=True),
        Field(
            "amount",
            "number",
            ("Balance (USD)", "Amount USD", "Amount (USD)"),
            currency="USD",
        ),
    ),
)
