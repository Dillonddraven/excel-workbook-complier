"""Identify financial argument literals with their original character spans."""

import re

from .model import Compilation


def embedded_assumptions(result: Compilation) -> list[dict]:
    rows = []
    roles = {
        "rate": "rate",
        "nominal_rate": "nominal_rate",
        "finance_rate": "finance_rate",
        "reinvest_rate": "reinvestment_rate",
        "nper": "periods",
        "pv": "present_value",
        "fv": "future_value",
        "pmt": "payment",
        "cost": "asset_cost",
        "life": "useful_life",
    }
    for f in result.formulas:
        expression = f.expression
        if not f.financial_calls:
            tokens = [t for t in f.tokens if t.kind != "whitespace"]
            for i, t in enumerate(tokens):
                if t.kind != "number":
                    continue
                end = t.end
                if i + 1 < len(tokens) and tokens[i + 1].text == "%":
                    end = tokens[i + 1].end
                    role = "percentage"
                elif (
                    tokens[i - 1].text == "*"
                    or (i + 1 < len(tokens) and tokens[i + 1].text == "*")
                ) and t.text not in {"0", "1"}:
                    role = "multiplier"
                else:
                    continue
                rows.append(
                    {
                        "cell": f"{f.source.sheet}!{f.source.cell}",
                        "role": role,
                        "value": expression[t.start : end],
                        "confidence": "low",
                        "start": t.start,
                        "end": end,
                        "detail": "Literal in a formula. Check whether this is an input or a fixed conversion.",
                    }
                )
            continue
        for call in f.financial_calls:
            for arg in call.arguments:
                if arg.role not in roles:
                    continue
                part = expression[arg.start : arg.end].strip()
                # Keep literal arithmetic distinct from referenced and nested inputs.
                if not part or len(part) > 120:
                    continue

                if not re.fullmatch(r"[-+*/%().\d\s]+", part) or not re.search(
                    r"\d", part
                ):
                    continue
                role = roles[arg.role]
                if call.name in {"NPV", "XNPV"} and arg.role == "rate":
                    role = "discount_rate"
                rows.append(
                    {
                        "cell": f"{f.source.sheet}!{f.source.cell}",
                        "role": role,
                        "value": part,
                        "confidence": "high",
                        "start": arg.start,
                        "end": arg.end,
                        "detail": f"Embedded in {call.name} argument {arg.role}. Verify the units and timing.",
                    }
                )
    return sorted(rows, key=lambda entry: entry["confidence"] != "high")
