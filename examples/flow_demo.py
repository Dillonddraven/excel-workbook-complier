"""Create editable starters and synthetic metadata for offline simulations."""

from pathlib import Path

from flow_compiler.cli import encode, private_file
from flow_compiler.plan import KINDS, SCHEMA, template


def create(directory: Path) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for kind in KINDS:
        private_file(directory / f"{kind}.flow.json", encode(template(kind)))
    plan = template("mail-pipeline")
    plan["concerns"] = ["financial"]
    plan["guards"].update(
        classification="confidential",
        senders=["intake@example.invalid"],
        approver="reviewer@example.invalid",
    )
    private_file(directory / "review.flow.json", encode(plan))
    private_file(directory / "workflow.schema.json", encode(SCHEMA))
    base = {
        "sender": "intake@example.invalid",
        "attachments": [
            {"extension": "pdf", "bytes": 222000},
            {"extension": "xlsx", "bytes": 32000},
        ],
    }
    for name, data in {
        "pending": base,
        "approved": base | {"approval": "approve"},
        "denied": base | {"approval": "reject"},
        "blocked": base | {"sender": "other@example.invalid", "approval": "approve"},
        "mixed": base
        | {
            "attachments": [*base["attachments"], {"extension": "exe", "bytes": 8}],
            "approval": "approve",
        },
        "pipeline": {"approval": "approve"},
    }.items():
        private_file(directory / f"{name}.event.json", encode(data))


if __name__ == "__main__":
    create(Path("demo-output/flows"))
