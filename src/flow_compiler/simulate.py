"""Local metadata-only decision examples. Never open attachments or call a connector."""

from __future__ import annotations

from .plan import (
    EMAIL,
    array,
    choices,
    integer,
    mail,
    normalize,
    obj,
    pipeline,
    string,
    validate,
)

OUTCOME = choices(("pending", "approve", "reject"))
FILE = obj(
    {
        "extension": string("[a-zA-Z0-9]{1,10}"),
        "bytes": integer(0, 100000000),
        "inline": {"type": "boolean"},
    },
    ("extension", "bytes"),
)


def simulate(plan: dict, event: dict) -> dict:
    p = normalize(plan)
    g = p["guards"]
    fields = {"approval": OUTCOME}
    if mail(p):
        fields.update(
            sender=EMAIL, attachments={**array(FILE, 100), "uniqueItems": False}
        )
    validate(event, obj(fields, ("sender", "attachments") if mail(p) else ()))

    def result(reason: str, count: int = 0, run: bool = False) -> dict:
        return {
            "simulation": True,
            "decision": reason,
            "would_save": count,
            "would_start_pipeline": run,
        }

    count = 0
    if mail(p):
        if not g["senders"]:
            return result("sender_policy_required")
        if g["senders"] != ["*"] and event["sender"].lower() not in g["senders"]:
            return result("sender_blocked")
        if len(event["attachments"]) > g["max_files"]:
            return result("batch_limit")
        files = [f for f in event["attachments"] if not f.get("inline", False)]
        count = len(files)
        if not count:
            return result("no_files")
        if any(f["extension"].lower() not in g["extensions"] for f in files):
            return result("type_blocked")
        if any(not 0 < f["bytes"] <= g["max_mb"] * 1048576 for f in files):
            return result("size_blocked")
    if g["approver"] and event.get("approval") != "approve":
        return result(
            "approval_rejected"
            if event.get("approval") == "reject"
            else "awaiting_approval"
        )
    return result("eligible", count, pipeline(p))
