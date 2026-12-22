"""Risk prompts. Human choices are local to one export, never part of a plan."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from .plan import (
    CLASSIFICATIONS,
    EXTENSIONS,
    mail,
    normalize,
    pipeline,
    placeholders,
    sensitive_name,
)

REASONS = ("isolated-test", "equivalent-control", "accepted-risk")


class Cancelled(Exception):
    """The user declined or did not complete a decision."""


def digest(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def concerns(p: dict) -> list[str]:
    signals = set(p["concerns"])
    if mail(p):
        signals.add("mail-attachments")
    if p["environment"] == "production":
        signals.add("production")
    if sensitive_name(p):
        signals.add("sensitive-name")
    if pipeline(p) and p["kind"] != "pipeline":
        signals.add("automatic-run")
    if p["guards"]["classification"] in ("confidential", "restricted"):
        signals.add("sensitive")
    return sorted(signals)


def exceptions(p: dict) -> dict[str, str]:
    g = p["guards"]
    issues = {}
    if mail(p):
        if g["senders"] == ["*"]:
            issues["all-senders"] = (
                "Every sender can submit files. A sender address alone cannot establish trust."
            )
        if g["approver"] and g["approver"].lower() in g["senders"]:
            issues["self-approval"] = (
                "An allowed sender is also the approver. Consider a separate reviewer."
            )
        if set(g["extensions"]) & {"zip", "xlsm"}:
            issues["active-content"] = (
                "Archives or macro workbooks need separate scanning and quarantine."
            )
        if g["max_mb"] > 5 or g["max_files"] > 5:
            issues["volume"] = (
                "Large batches may exceed connector limits and increase processing costs."
            )
    if p["kind"] == "scheduled" and p["every_hours"] < 6:
        issues["frequency"] = (
            "Frequent starts can overlap existing pipeline runs and incur costs."
        )
    if g["classification"] == "public" and (
        set(concerns(p))
        & {"personal", "financial", "regulated", "sensitive-name", "sensitive"}
    ):
        issues["classification"] = (
            "Public classification conflicts with potential sensitive data. Confirm the intended classification."
        )
    if not g["approver"] and concerns(p):
        issues["no-approval"] = (
            "Matching events will run without a separate approval. Check who can trigger this flow."
        )
    return issues


def questions(p: dict) -> dict:
    """Return only field identifiers and fixed messages, never actual addresses."""
    fields = {
        "classification": "What sensitivity applies to this data?",
        "environment": "Is this a sandbox or production environment?",
    }
    if mail(p):
        fields.update(
            senders="Which exact sender addresses may submit files?",
            extensions="Which file extensions are expected?",
            max_mb="What is the largest permitted attachment in MiB?",
            max_files="How many attachments may one message contain?",
            sharepoint="Who can read the destination folder and what retention and scanning rules apply?",
        )
    if pipeline(p):
        fields["pipeline"] = (
            "Which Data Factory pipeline is authorized, and can it safely handle duplicate starts?"
        )
    if p["kind"] == "scheduled":
        fields["every_hours"] = "How many hours should elapse between starts?"
    fields["approver"] = (
        "Who should approve each run before any file is downloaded or pipeline starts?"
    )
    return {
        "kind": p["kind"],
        "requires_user_review": True,
        "signals": concerns(p),
        "questions": fields,
        "replace_before_export": placeholders(p),
        "proposed_exceptions": exceptions(p),
        "next": "Ask the owner for guardrails. Keep credentials and message data out of the plan. The owner completes uwf export locally.",
    }


def review(
    plan: dict, ask: Callable[[str], str], tell: Callable[[str], None]
) -> tuple[dict, dict]:
    p = normalize(deepcopy(plan))
    original = digest(p)
    tell(
        "LOCAL REVIEW · No connectors will run. Do not enter credentials or message content."
    )

    def choice(label: str, default: str = "") -> str:
        answer = ask(f"{label}" + (f" [{default}]" if default else "") + " > ").strip()
        return answer or default

    def required(label: str) -> str:
        value = choice(label)
        if not value:
            raise Cancelled("A destination or connection reference is missing")
        return value

    # Keep private resource names and addresses out of the agent's context.
    p["environment"] = choice(
        "Target environment (sandbox or production)", p["environment"]
    ).lower()
    if mail(p) and "sharepoint.site" in placeholders(p):
        p["sharepoint"]["site"] = required(
            "SharePoint site URL without query parameters"
        )
        p["sharepoint"]["folder"] = required(
            "Existing library and folder path beginning with /"
        )
    if pipeline(p) and "pipeline.subscription" in placeholders(p):
        for key, label in (
            ("subscription", "Subscription ID"),
            ("group", "Resource group"),
            ("factory", "Data Factory name"),
            ("name", "Pipeline name"),
        ):
            p["pipeline"][key] = required(label)
    for role, logical in p["connections"].items():
        if role != "approvals" and logical.startswith("demo_"):
            p["connections"][role] = required(
                f"Dataverse logical connection reference for {role}"
            )
    p = normalize(p)
    tell(f"Flow {p['name']}  |  Trigger {p['kind']}  |  Environment {p['environment']}")
    if p["kind"] == "scheduled":
        tell(f"Every {p['every_hours']} hours, starting when enabled.")
    if mail(p):
        tell("Outlook Inbox → " + p["sharepoint"]["site"] + p["sharepoint"]["folder"])
        tell(
            "Check folder permissions, retention, authenticated mail filtering and malware scanning. Extensions alone cannot validate content."
        )
    if pipeline(p):
        t = p["pipeline"]
        tell(
            "Azure Data Factory → "
            + "/".join(t[k] for k in ("subscription", "group", "factory", "name"))
        )
        tell(
            "No mail payload is forwarded. Starts can repeat. Check pipeline permissions, idempotence and cost."
        )
    tell("Connection references " + json.dumps(p["connections"], sort_keys=True))
    tell("Risk signals " + (", ".join(concerns(p)) or "none identified"))
    g = p["guards"]

    g["classification"] = choice(
        "Classification (" + ", ".join(CLASSIFICATIONS[1:]) + ")",
        g["classification"] if g["classification"] != "unspecified" else "",
    ).lower()
    if g["classification"] not in CLASSIFICATIONS[1:]:
        raise Cancelled("Specify a classification before export")
    if mail(p):
        senders = choice(
            "Allowed sender emails, comma-separated. * requests an exception",
            ",".join(g["senders"]),
        )
        if not senders:
            raise Cancelled("Specify senders or explicitly request an exception")
        g["senders"] = [s.strip().lower() for s in senders.split(",")]
        extensions = choice(
            "Allowed extensions (" + ", ".join(EXTENSIONS) + ")",
            ",".join(g["extensions"]),
        )
        g["extensions"] = [v.strip().lower() for v in extensions.split(",")]
        for key, label, limit in [
            ("max_mb", "Maximum MiB per file", 25),
            ("max_files", "Maximum attachments per message", 20),
        ]:
            raw = choice(f"{label} (1–{limit})", str(g[key]))
            if not raw.isascii() or not raw.isdecimal() or len(raw) > 2:
                raise ValueError(f"Invalid {key}")
            g[key] = int(raw)
    if concerns(p):
        tell("Recommended guardrail: require an independent approval before each run.")
    who = choice(
        "Approver email, or type none to run without approval", g["approver"]
    ).lower()
    if not who:
        raise Cancelled("Choose an approver or explicitly type none")
    g["approver"] = "" if who == "none" else who
    if g["approver"] and p["connections"].get("approvals", "demo_").startswith("demo_"):
        p["connections"]["approvals"] = required(
            "Dataverse logical connection reference for approvals"
        )
    p = normalize(p)
    missing = placeholders(p)
    if missing:
        raise ValueError("Replace demo settings first: " + ", ".join(missing))
    tell("Final connections " + json.dumps(p["connections"], sort_keys=True))
    tell("Effective controls " + json.dumps(p["guards"], sort_keys=True))
    overrides = {}
    for code, warning in exceptions(p).items():
        tell(f"EXCEPTION {code} — {warning}")
        reason = choice(
            "To accept this exception type OVERRIDE "
            + code
            + " followed by one of "
            + ", ".join(REASONS)
        )
        if reason not in {f"OVERRIDE {code} {r}" for r in REASONS}:
            raise Cancelled("Exception declined. No draft written.")
        overrides[code] = reason.split()[-1]
    fingerprint = digest(p)
    confirmation = "EXPORT " + fingerprint[:10]
    if choice("To write this disabled draft type " + confirmation) != confirmation:
        raise Cancelled("Export cancelled")
    return p, {
        "version": 1,
        "proposed_sha256": original,
        "effective_sha256": fingerprint,
        "signals": concerns(p),
        "classification": p["guards"]["classification"],
        "runtime_approval": bool(p["guards"]["approver"]),
        "overrides": overrides,
    }


def verified(p: dict, receipt: dict[str, Any]) -> None:
    if (
        receipt.get("version") != 1
        or not isinstance(receipt.get("overrides"), dict)
        or receipt.get("classification") != p["guards"]["classification"]
        or receipt.get("runtime_approval") is not bool(p["guards"]["approver"])
        or receipt.get("signals") != concerns(p)
        or digest(p) != receipt.get("effective_sha256")
        or p["guards"]["classification"] == "unspecified"
        or (mail(p) and not p["guards"]["senders"])
        or placeholders(p)
        or set(receipt.get("overrides", {})) != set(exceptions(p))
        or any(reason not in REASONS for reason in receipt["overrides"].values())
    ):
        raise ValueError("Plan or exception set changed. Review again.")
