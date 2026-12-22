"""Offline, synthetic checks. No tenant, connectors, tokens or file contents."""

import json
import os
import re
import sys
from copy import deepcopy

import pytest

pytest.importorskip("jsonschema")
from jsonschema import Draft202012Validator

from flow_compiler import cli
from flow_compiler.definition import compile_draft
from flow_compiler.plan import KINDS, SCHEMA, mail, normalize, read, template
from flow_compiler.review import Cancelled, concerns, exceptions, questions, review
from flow_compiler.simulate import simulate


def sample(kind="mail-pipeline"):
    p = template(kind)
    p["connections"] = {k: f"lab_{k}" for k in p["connections"]}
    p["guards"].update(classification="confidential", approver="owner@example.invalid")
    if mail(p):
        p["sharepoint"]["site"] = "https://fictional.sharepoint.com/sites/Restricted"
        p["guards"]["senders"] = ["Intake@example.invalid"]
    if "pipeline" in p:
        p["pipeline"]["subscription"] = "11111111-1111-1111-1111-111111111111"
    return normalize(p)


def answer(message):
    if "type EXPORT " in message:
        return re.search(r"EXPORT [0-9a-f]{10}", message)[0]
    if "type OVERRIDE " in message:
        return re.search(r"OVERRIDE [a-z-]+", message)[0] + " isolated-test"
    return ""


def approve(p):
    return review(p, answer, lambda _: None)


def walk(actions):
    for name, a in actions.items():
        assert all(
            k in actions and v == ["Succeeded"] for k, v in a["runAfter"].items()
        )
        yield name, a
        yield from walk(a.get("actions", {}))
        yield from walk(a.get("else", {}).get("actions", {}))


@pytest.mark.parametrize("kind", KINDS)
def test_templates_and_connector_integrity(kind):
    Draft202012Validator.check_schema(SCHEMA)
    p = template(kind)
    Draft202012Validator(SCHEMA).validate(p)
    assert questions(normalize(p))["replace_before_export"]
    p, decision = approve(sample(kind))
    request = compile_draft(p, decision)
    assert (
        request["category"] == 5 and request["type"] == 1 and "statecode" not in request
    )
    d = json.loads(request["clientdata"])["properties"]
    definition = d["definition"]
    refs = d["connectionReferences"]
    assert len(definition["triggers"]) == 1
    trigger = next(iter(definition["triggers"].values()))
    actions = dict(walk(definition["actions"]))
    assert ("Start_pipeline" in actions) == (kind != "mail")
    assert ("Save_file" in actions) == mail(p)
    assert "Request_approval" in actions
    assert actions["Approved"]["runAfter"] == {"Request_approval": ["Succeeded"]}
    assert "'Approve'" in actions["Approved"]["expression"]
    assert not actions["Approved"]["else"]["actions"]
    assert "triggerBody" not in json.dumps(actions["Request_approval"])
    assert (
        actions["Request_approval"]["inputs"]["parameters"][
            "WebhookApprovalCreationInput/enableReassignment"
        ]
        is False
    )
    for step in [trigger, *actions.values()]:
        if step["type"].startswith("OpenApiConnection"):
            host = step["inputs"]["host"]
            assert host["apiId"].endswith("/" + host["connectionName"])
            assert (
                refs[host["connectionName"]]["connection"][
                    "connectionReferenceLogicalName"
                ]
                in p["connections"].values()
            )
            assert step["runtimeConfiguration"]["secureData"]["properties"] == [
                "inputs",
                "outputs",
            ]
        if step["type"] == "If":
            expr = step["expression"]
            assert expr.startswith("@") and expr.count("(") == expr.count(")")
    if kind == "scheduled":
        assert trigger["recurrence"] == {"frequency": "Hour", "interval": 24}
    elif kind == "pipeline":
        assert trigger["kind"] == "Button"
    if "Start_pipeline" in actions:
        start = actions["Start_pipeline"]["inputs"]
        assert set(start["parameters"]) == {
            "subscriptionId",
            "resourceGroupName",
            "dataFactoryName",
            "pipelineName",
        }
        assert start["retryPolicy"] == {"type": "none"}
        assert "trigger" not in json.dumps(start)


def test_all_saves_must_succeed_before_start():
    p, r = approve(sample())
    definition = json.loads(compile_draft(p, r)["clientdata"])["properties"][
        "definition"
    ]
    trigger = definition["triggers"]["Inbox"]
    assert trigger["inputs"]["parameters"]["includeAttachments"] is False
    assert trigger["inputs"]["parameters"]["from"] == "intake@example.invalid"
    assert trigger["splitOn"] == "@triggerOutputs()?['body/value']"
    top = definition["actions"]
    assert set(top) == {"Allowed_envelope", "Initialize_count"}
    gate = top["Allowed_envelope"]
    assert "triggerBody()?['from']" in gate["expression"]
    group = gate["actions"]
    assert group["Safe_batch"]["runAfter"] == {"Eligible": ["Succeeded"]}
    assert "body('Eligible')" in group["Safe_batch"]["expression"]
    actions = group["Safe_batch"]["actions"]["Approved"]["actions"]
    done = actions["All_saved"]
    assert done["runAfter"] == {"For_each_file": ["Succeeded"]}
    assert "variables('saved')" in done["expression"]
    assert list(done["actions"]) == ["Start_pipeline"]
    assert done["else"]["actions"]["Incomplete_batch"]["type"] == "Terminate"
    loop = actions["For_each_file"]
    assert loop["runtimeConfiguration"]["concurrency"]["repetitions"] == 1
    verified = loop["actions"]["Verified"]
    assert verified["runAfter"] == {"Download": ["Succeeded"]}
    assert "contentBytes" in verified["expression"] and "mod(" in verified["expression"]
    assert verified["actions"]["Count_saved"]["runAfter"] == {
        "Save_file": ["Succeeded"]
    }
    upload = verified["actions"]["Save_file"]["inputs"]
    assert upload["parameters"]["name"].startswith("@concat(guid(),")
    assert upload["parameters"]["folderPath"] == p["sharepoint"]["folder"]
    assert upload["retryPolicy"] == {"type": "none"}
    assert not verified["else"]["actions"]


@pytest.mark.parametrize(
    "field,bad",
    [
        ("site", "https://fictional.sharepoint.com.bad.org/sites/secret"),
        ("site", "http://fictional.sharepoint.com/sites/x"),
        ("site", "https://fictional.sharepoint.com/sites/a?token=secret"),
        ("folder", "/Shared Documents/../outside"),
        ("folder", "/Shared/@{triggerBody()}"),
        ("folder", "/Files/safe\n"),
        ("folder", "/Files/%2e%2e"),
        ("folder", "/Docs//a"),
        ("folder", "/Docs/hidden./a"),
        ("folder", "/Docs/\\other"),
    ],
)
def test_destination_is_static(field, bad):
    p = sample()
    p["sharepoint"][field] = bad
    with pytest.raises(ValueError):
        normalize(p)


@pytest.mark.parametrize(
    "guards",
    [
        {"approved": True},
        {"max_mb": True},
        {"max_mb": 26},
        {"max_files": 0},
        {"max_files": 2.0},
        {"senders": ["a@example.invalid", "A@example.invalid"]},
        {"senders": ["*@example.org"]},
        {"senders": ["a@example.com;b@example.com"]},
        {"senders": ["@{abc}"]},
        {"extensions": ["exe"]},
        {"extensions": []},
        {"extensions": ["csv", "csv"]},
        {"approver": "not a user"},
        {"approver": "boss@example.org\n"},
        {"overrides": ["no-approval"]},
    ],
)
def test_bad_guards(guards):
    p = sample()
    p["guards"].update(guards)
    with pytest.raises(ValueError):
        normalize(p)


@pytest.mark.parametrize(
    "change",
    [
        {"token": "private-token"},
        {"webhook": "https://example.org"},
        {"kind": "arbitrary"},
        {"actions": []},
        {"name": "@{triggerBody()}"},
        {"name": "Bearer PrivatePassword"},
        {"name": "ghp_SyntheticValue"},
        {"version": True},
        {"confirmed": True},
        {"concerns": ["unknown"]},
    ],
)
def test_no_raw_expressions_or_credentials(change):
    with pytest.raises(ValueError):
        normalize(sample() | change)


def test_invalid_or_duplicate_plan(tmp_path):
    path = tmp_path / "in.flow.json"
    for data in (b'{"a":"b","a":"c"}', b"[]", b"\xff", b"x" * 65537):
        path.write_bytes(data)
        with pytest.raises(ValueError):
            read(path)


def test_check_returns_static_prompts_only():
    p = sample()
    p["concerns"] = ["regulated"]
    result = questions(p)
    assert {"automatic-run", "mail-attachments", "regulated", "sensitive"} <= set(
        result["signals"]
    )
    assert {
        "sharepoint",
        "pipeline",
        "classification",
        "approver",
        "senders",
    } <= result["questions"].keys()
    for value in ("example.invalid", "fictional", "ImportFiles", "11111111"):
        assert value not in json.dumps(result)
    minimal = sample("pipeline")
    minimal["guards"].update(classification="internal", approver="")
    assert not exceptions(minimal)
    minimal["name"] = "Run payroll"
    assert "sensitive-name" in concerns(minimal)
    assert "no-approval" in exceptions(minimal)


def test_accept_independent_overrides_and_recheck():
    p = sample()
    p["guards"].update(senders=["*"], max_files=6, approver="", extensions=["zip"])

    def respond(msg):
        return "none" if msg.startswith("Approver") else answer(msg)

    chosen, receipt = review(p, respond, lambda _: None)
    assert set(receipt["overrides"]) == {
        "all-senders",
        "volume",
        "no-approval",
        "active-content",
    }
    assert "@" not in json.dumps(receipt)
    body = compile_draft(chosen, receipt)["clientdata"]
    assert "Request_approval" not in body and "shared_approvals" not in body
    assert (
        "from"
        not in json.loads(body)["properties"]["definition"]["triggers"]["Inbox"][
            "inputs"
        ]["parameters"]
    )
    changed = deepcopy(chosen)
    changed["sharepoint"]["folder"] = "/Other"
    with pytest.raises(ValueError):
        compile_draft(changed, receipt)
    del receipt["overrides"]["all-senders"]
    with pytest.raises(ValueError):
        compile_draft(chosen, receipt)


def test_explicit_human_guardrails_replace_agent_proposal():
    p = sample()
    p["guards"].update(senders=["*"], extensions=["zip"], max_files=20, approver="")
    prompts = iter(
        [
            "",
            "restricted",
            "only@example.invalid",
            "pdf",
            "2",
            "1",
            "review@example.invalid",
        ]
    )
    chosen, receipt = review(
        p,
        lambda msg: next(prompts) if not msg.startswith("To write") else answer(msg),
        lambda _: None,
    )
    assert not receipt["overrides"]
    assert receipt["effective_sha256"] != receipt["proposed_sha256"]
    flow = compile_draft(chosen, receipt)["clientdata"]
    assert "only@example.invalid" in flow and "2097152" in flow and "zip" not in flow
    assert p["guards"]["senders"] == ["*"]


@pytest.mark.parametrize(
    "which", ["classification", "sender", "approval", "override", "final"]
)
def test_decline_is_closed(which):
    p = sample()
    p["guards"]["senders"] = ["*"]
    prefix = {
        "classification": "Classification",
        "sender": "Allowed sender",
        "approval": "Approver",
        "override": "To accept",
        "final": "To write",
    }[which]
    if which == "classification":
        p["guards"]["classification"] = "unspecified"
    if which == "sender":
        p["guards"]["senders"] = []
    if which == "approval":
        p["guards"]["approver"] = ""
    with pytest.raises(Cancelled):
        review(
            p, lambda msg: "" if msg.startswith(prefix) else answer(msg), lambda _: None
        )


@pytest.mark.parametrize(
    "inputs,decision",
    [
        ({"sender": "intruder@example.invalid"}, "sender_blocked"),
        ({"attachments": []}, "no_files"),
        (
            {"attachments": [{"extension": "jpg", "inline": True, "bytes": 2}]},
            "no_files",
        ),
        (
            {
                "attachments": [
                    {"extension": "exe", "bytes": 3},
                    {"extension": "pdf", "bytes": 20},
                ]
            },
            "type_blocked",
        ),
        ({"attachments": [{"extension": "xlsx", "bytes": 5242881}]}, "size_blocked"),
        ({"attachments": [{"extension": "xlsx", "bytes": 0}]}, "size_blocked"),
        ({"attachments": [{"extension": "pdf", "bytes": 50}] * 6}, "batch_limit"),
        ({"approval": "pending"}, "awaiting_approval"),
        ({"approval": "reject"}, "approval_rejected"),
        ({}, "eligible"),
    ],
)
def test_metadata_only_simulation(inputs, decision):
    event = {
        "sender": "INTAKE@example.invalid",
        "attachments": [
            {"extension": "PDF", "bytes": 5242880},
            {"extension": "jpg", "bytes": 803, "inline": True},
        ],
        "approval": "approve",
    }
    result = simulate(sample(), event | inputs)
    assert result["decision"] == decision
    assert result["would_start_pipeline"] == (decision == "eligible")
    assert result["would_save"] == int(decision == "eligible")
    assert "@" not in json.dumps(result)


def test_human_terminal_required(tmp_path, monkeypatch, capsys):
    plan = tmp_path / "a.flow.json"
    out = tmp_path / "output"
    plan.write_bytes(cli.encode(sample()))
    monkeypatch.setattr(sys, "argv", ["uwf", "export", str(plan), "--out", str(out)])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main() == 3
    assert "interactive" in capsys.readouterr().err
    assert not out.exists()


def test_cli_exports_private_folder_and_detects_drift(tmp_path, monkeypatch, capsys):
    path = tmp_path / "p.flow.json"
    out = tmp_path / "output"
    path.write_bytes(cli.encode(sample()))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(cli, "_ask", answer)
    monkeypatch.setattr(sys, "argv", ["uwf", "export", str(path), "--out", str(out)])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["deployed"] is False
    assert cli.verify(out)["ok"]
    if os.name == "posix":
        assert not out.stat().st_mode & 0o077
        assert all(not p.stat().st_mode & 0o077 for p in out.iterdir())
    assert cli.main() == 2
    (out / "workflow.json").write_text("{}")
    with pytest.raises(ValueError):
        cli.verify(out)


def test_cli_diagnostics_do_not_return_data(tmp_path, monkeypatch, capsys):
    path = tmp_path / "p.flow.json"
    path.write_bytes(cli.encode(sample() | {"secret": "please-dont-echo"}))
    monkeypatch.setattr(sys, "argv", ["uwf", "check", str(path)])
    assert cli.main() == 2
    assert "please-dont-echo" not in capsys.readouterr().err


def test_reviewed_file_cannot_change_while_prompting(tmp_path, monkeypatch):
    path = tmp_path / "plan.json"
    out = tmp_path / "out"
    path.write_bytes(cli.encode(sample()))

    def change(msg):
        path.write_bytes(cli.encode(sample() | {"environment": "production"}))
        return answer(msg)

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(cli, "_ask", change)
    with pytest.raises(Cancelled):
        cli.export(path, out)
    assert not out.exists()


def test_operator_can_bind_placeholder_template_privately():
    plan = template("mail-pipeline")
    prompts = {
        "Target environment": "production",
        "SharePoint site": "https://fictional.sharepoint.com/sites/Review",
        "Existing library": "/Shared Documents/Quarantine",
        "Subscription ID": "11111111-1111-1111-1111-111111111111",
        "Resource group": "analytics",
        "Data Factory name": "factory-lab",
        "Pipeline name": "CleanData",
        "Classification": "restricted",
        "Allowed sender": "owner@example.invalid",
        "Approver email": "reviewer@example.invalid",
    }

    def respond(msg):
        if msg.startswith("Dataverse logical"):
            return "lab_" + msg.split(" >")[0].split()[-1]
        return next((v for k, v in prompts.items() if msg.startswith(k)), answer(msg))

    chosen, receipt = review(plan, respond, lambda _: None)
    assert plan == template("mail-pipeline")
    assert chosen["environment"] == "production"
    assert "demo_" not in compile_draft(chosen, receipt)["clientdata"]
    assert "example.invalid" not in json.dumps(receipt)


def test_simulation_rejects_body_content_and_file_names():
    for field in ("contentBytes", "name", "body"):
        with pytest.raises(ValueError):
            simulate(
                sample(),
                {
                    "sender": "a@example.invalid",
                    "attachments": [{"extension": "pdf", "bytes": 3, field: "data"}],
                },
            )


def test_high_frequency_and_sensitive_defaults():
    p = sample("scheduled")
    p["every_hours"] = 1
    p["concerns"] = ["personal"]
    p["guards"].update(classification="public", approver="")
    assert set(exceptions(p)) == {"frequency", "classification", "no-approval"}
    with pytest.raises(Cancelled):
        review(template("scheduled"), lambda prompt: "", lambda _: None)


def test_approval_can_be_declined_per_run_without_export_override():
    p = sample("pipeline")
    assert simulate(p, {})["decision"] == "awaiting_approval"
    assert not simulate(p, {"approval": "reject"})["would_start_pipeline"]
    assert simulate(p, {"approval": "approve"})["would_start_pipeline"]


def test_approval_conflict():
    p = sample()
    p["guards"]["approver"] = p["guards"]["senders"][0]
    assert set(exceptions(p)) == {"self-approval"}
