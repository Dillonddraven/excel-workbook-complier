"""Generate drafts locally. There is no network, activation or unattended consent path."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .definition import compile_draft
from .plan import KINDS, SCHEMA, normalize, read, template
from .review import Cancelled, questions, review
from .simulate import simulate

GUIDE = """# Power Automate draft

Keep this directory private. The workflow can contain business addresses, recipient lists and resource identifiers. The review file records the decisions for this draft.

1. Inspect effective-plan.json and definition.json locally. Check the actual permissions of each identity and destination. Confirm tenant data policies, retention, sharing, connector licensing and any malware scanning requirements.
2. In an isolated Dataverse test environment, have an authorized maker map the specified logical connection references to least-privilege connections. Do not paste tokens into a file or conversation.
3. Use the authenticated Dataverse Web API to POST workflow.json as JSON to the environment's /api/data/v9.2/workflows collection. This is a create request body. Each submission creates another flow. Do not upload the file as a solution ZIP.
4. Check that the new flow is Off. Open it in Power Automate and use Flow Checker. Confirm the target environment, references, secured history settings, trigger filters, and approver. Check who can start, edit or view the flow. Reject any unexpected sharing. A sandbox label in a plan does not bind a tenant.
5. Only after explicit authorization, test with synthetic inputs in the sandbox. Verify denied inputs, rejected approvals, timeouts, run history and duplicate delivery. Confirm separate authorization before enabling for real data. Disable the flow to stop new triggers and check any existing runs.

Connector settings and definitions can vary by tenant. See https://learn.microsoft.com/en-us/power-automate/manage-flows-with-code for the documented creation process.

For email flows the count limit includes inline attachments. Inline files are ignored after that check. One disallowed non-inline attachment blocks the batch. Saved names use a random identifier and an allowed extension. Partial writes are possible on later errors. If the pipeline step exists it follows successful saves only, uses its configured defaults, and receives no message data. A successful start does not establish pipeline completion. Check for partial writes and duplicate starts before retrying.
"""


def encode(obj: dict) -> bytes:
    return (json.dumps(obj, indent=2, allow_nan=False) + "\n").encode()


def private_file(path: Path, data: bytes) -> None:
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as f:
        f.write(data)


def _ask(prompt: str) -> str:
    print(prompt, end="", file=sys.stderr, flush=True)
    return input()


def export(path: Path, out: Path) -> dict:
    if os.path.lexists(out):
        raise ValueError("Choose a new output directory")
    p = normalize(read(path))
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise Cancelled(
            "User review needs an interactive terminal. Run uwf check for the questions."
        )
    chosen, receipt = review(p, _ask, lambda text: print(text, file=sys.stderr))
    if normalize(read(path)) != p:
        raise Cancelled("The plan changed during review. Review the new plan.")
    draft = compile_draft(chosen, receipt)
    data = encode(draft)
    receipt.update(
        reviewed_utc=datetime.now(UTC).isoformat(),
        workflow_sha256=hashlib.sha256(data).hexdigest(),
    )
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".uwf-") as tmp:
        stage = Path(tmp) / "draft"
        stage.mkdir(mode=0o700)
        private_file(stage / "workflow.json", data)
        private_file(
            stage / "definition.json",
            encode(json.loads(draft["clientdata"])["properties"]["definition"]),
        )
        private_file(stage / "review.json", encode(receipt))
        private_file(stage / "effective-plan.json", encode(chosen))
        private_file(stage / "README.md", GUIDE.encode())
        private_file(stage / ".gitignore", b"*\n")
        if os.path.lexists(out):
            raise ValueError("Destination already exists")
        stage.rename(out)
    return {
        "ok": True,
        "status": "draft_only",
        "deployed": False,
        "overrides": list(receipt["overrides"]),
    }


def verify(folder: Path) -> dict:
    """Detect stale or edited artifacts. A local digest is not proof of user identity."""
    plan = normalize(read(folder / "effective-plan.json"))
    receipt = read(folder / "review.json")
    draft = compile_draft(plan, receipt)
    expected = encode(draft)
    definition = encode(json.loads(draft["clientdata"])["properties"]["definition"])
    if receipt.get("workflow_sha256") != hashlib.sha256(expected).hexdigest():
        raise ValueError("Workflow digest mismatch. Review and export again.")
    for name, trust in (("workflow.json", expected), ("definition.json", definition)):
        file = folder / name
        if (
            file.is_symlink()
            or not file.is_file()
            or file.stat().st_size != len(trust)
            or file.read_bytes() != trust
        ):
            raise ValueError("Changed draft artifact. Review and export again.")
    return {"ok": True, "status": "matches_review", "deployed": False}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prepare reviewed Power Automate drafts offline"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("schema", help="Print the JSON Schema for agents")
    verify_command = commands.add_parser(
        "verify", help="Check exported files against the local review"
    )
    verify_command.add_argument("folder", type=Path)
    init = commands.add_parser(
        "init", help="Create an example plan with placeholder connections"
    )
    init.add_argument("kind", choices=KINDS)
    init.add_argument("--out", type=Path)
    for cmd, helptext in [
        ("check", "Validate and return redacted risk questions"),
        ("simulate", "Test a synthetic metadata event without side effects"),
        ("export", "Review interactively and create a private draft folder"),
    ]:
        sub = commands.add_parser(cmd, help=helptext)
        sub.add_argument("plan", type=Path)
        if cmd == "simulate":
            sub.add_argument("event", type=Path)
        if cmd == "export":
            sub.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result: dict
    try:
        if args.command == "schema":
            result = SCHEMA
        elif args.command == "init":
            result = template(args.kind)
            if args.out:
                private_file(args.out, encode(result))
                result = {
                    "ok": True,
                    "next": "Run uwf check. The owner can fill in the demo settings privately at export.",
                }
        elif args.command == "verify":
            result = verify(args.folder)
        elif args.command == "export":
            result = export(args.plan, args.out)
        else:
            p = normalize(read(args.plan))
            result = (
                questions(p)
                if args.command == "check"
                else simulate(p, read(args.event))
            )
        print(json.dumps(result, indent=2))
        return 0
    except (Cancelled, KeyboardInterrupt, EOFError) as exc:
        message = str(exc) if isinstance(exc, Cancelled) else "User review cancelled"
        print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
        return 3
    except (OSError, ValueError, ImportError) as exc:
        message = (
            "Cannot read or create the requested files"
            if isinstance(exc, OSError)
            else str(exc)
        )
        if isinstance(exc, ImportError):
            message = "Install the flows extra to validate plans."
        print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
        return 2
