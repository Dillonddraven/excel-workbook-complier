"""Compile reviewed plans into Dataverse workflows create-request bodies."""

from __future__ import annotations

import json
from typing import Any

from .plan import mail, normalize, pipeline
from .review import verified

CONNECTORS = {
    "outlook": "shared_office365",
    "sharepoint": "shared_sharepointonline",
    "approvals": "shared_approvals",
    "factory": "shared_azuredatafactory",
}
AUTH = "@parameters('$authentication')"


def secure() -> dict:
    return {"secureData": {"properties": ["inputs", "outputs"]}}


def after(name: str) -> dict:
    return {name: ["Succeeded"]}


def connector(
    role: str,
    operation: str,
    parameters: dict,
    *,
    kind: str = "OpenApiConnection",
    writes: bool = False,
) -> dict:
    api = CONNECTORS[role]
    inputs: dict[str, Any] = {
        "host": {
            "apiId": "/providers/Microsoft.PowerApps/apis/" + api,
            "connectionName": api,
            "operationId": operation,
        },
        "parameters": parameters,
        "authentication": AUTH,
    }
    if writes:
        inputs["retryPolicy"] = {"type": "none"}
    return {
        "type": kind,
        "inputs": inputs,
        "runAfter": {},
        "runtimeConfiguration": secure(),
    }


def condition(
    test: str, actions: dict, depends: str = "", otherwise: dict | None = None
) -> dict:
    return {
        "type": "If",
        "expression": "@" + test,
        "actions": actions,
        "else": {"actions": otherwise or {}},
        "runAfter": after(depends) if depends else {},
    }


def trigger(p: dict) -> dict:
    if mail(p):
        g = p["guards"]
        params = {
            "fetchOnlyWithAttachment": True,
            "includeAttachments": False,
            "folderPath": "Inbox",
        }
        if g["senders"] != ["*"]:
            params["from"] = ";".join(g["senders"])
        event = connector(
            "outlook", "OnNewEmailV3", params, kind="OpenApiConnectionNotification"
        )
        del event["runAfter"]
        event["splitOn"] = "@triggerOutputs()?['body/value']"
        return {"Inbox": event}
    if p["kind"] == "scheduled":
        return {
            "Schedule": {
                "type": "Recurrence",
                "recurrence": {"frequency": "Hour", "interval": p["every_hours"]},
            }
        }
    return {
        "manual": {
            "type": "Request",
            "kind": "Button",
            "inputs": {"schema": {"type": "object", "properties": {}, "required": []}},
        }
    }


def approval(p: dict, actions: dict) -> dict:
    who = p["guards"]["approver"]
    if not who:
        return actions
    operation = {
        "mail": "save files",
        "mail-pipeline": "save files and start pipeline",
        "scheduled": "start scheduled pipeline",
        "pipeline": "start pipeline",
    }[p["kind"]]
    request = connector(
        "approvals",
        "StartAndWaitForAnApproval",
        {
            "approvalType": "Basic",
            "WebhookApprovalCreationInput/title": f"Review {p['environment']} request to {operation}",
            "WebhookApprovalCreationInput/assignedTo": who,
            "WebhookApprovalCreationInput/details": "@concat('Verify the source and destination in the authorized system. Run ',workflow()?['run']?['name'])",
            "WebhookApprovalCreationInput/enableNotifications": True,
            "WebhookApprovalCreationInput/enableReassignment": False,
        },
        kind="OpenApiConnectionWebhook",
    )
    return {
        "Request_approval": request,
        "Approved": condition(
            "equals(body('Request_approval')?['outcome'],'Approve')",
            actions,
            "Request_approval",
        ),
    }


def start(p: dict) -> dict:
    t = p["pipeline"]
    return {
        "Start_pipeline": connector(
            "factory",
            "CreatePipelineRun",
            {
                "subscriptionId": t["subscription"],
                "resourceGroupName": t["group"],
                "dataFactoryName": t["factory"],
                "pipelineName": t["name"],
            },
            writes=True,
        )
    }


def _member(options: list[str], value: str) -> str:
    # All option values pass the closed ASCII grammar, with no quotes or delimiters.
    return f"contains(split('{';'.join(options)}',';'),toLower(coalesce({value},'')))"


def _eligible(g: dict, ref: str) -> str:
    limit = g["max_mb"] * 1048576
    size = f"coalesce({ref}?['size'],0)"
    name = f"coalesce({ref}?['name'],'')"
    extension = _member(g["extensions"], f"last(split({name},'.'))")
    return (
        f"and(equals({ref}?['isInline'],false),not(empty({ref}?['id'])),"
        f"greater({size},0),lessOrEquals({size},{limit}),"
        f"contains({name},'.'),{extension})"
    )


def _query(source: str, test: str, depends: str = "") -> dict:
    return {
        "type": "Query",
        "inputs": {"from": "@" + source, "where": "@" + test},
        "runAfter": after(depends) if depends else {},
        "runtimeConfiguration": secure(),
    }


def _save(p: dict) -> dict:
    dest = p["sharepoint"]
    g = p["guards"]
    # Loop over indices so the loop variable contains no attachment metadata.
    meta = "body('Files')[items('For_each_file')]"
    body = "body('Download')"
    data = body + "?['contentBytes']"
    fetch = connector(
        "outlook",
        "GetAttachment_V2",
        {"messageId": "@triggerBody()?['id']", "attachmentId": "@" + meta + "?['id']"},
    )
    write = connector(
        "sharepoint",
        "CreateFile",
        {
            "dataset": dest["site"],
            "folderPath": dest["folder"],
            "name": "@concat(guid(),'.',toLower(last(split(body('Download')?['name'],'.'))))",
            "body": f"@base64ToBinary({data})",
        },
        writes=True,
    )
    count = {
        "type": "IncrementVariable",
        "inputs": {"name": "saved", "value": 1},
        "runAfter": after("Save_file"),
    }
    # Reject inconsistent byte counts including the last, padded Base64 group.
    encoded = f"coalesce({data},'')"
    actual = f"sub(mul(div(length({encoded}),4),3),if(endsWith({encoded},'=='),2,if(endsWith({encoded},'='),1,0)))"
    check = (
        f"and({_eligible(g, body)},equals({body}?['id'],{meta}?['id']),"
        f"equals({body}?['name'],{meta}?['name']),equals({body}?['size'],{meta}?['size']),"
        f"not(empty({data})),equals(mod(length({encoded}),4),0),equals({actual},{body}?['size']))"
    )
    loop = {
        "type": "Foreach",
        "foreach": "@range(0,length(body('Files')))",
        "runtimeConfiguration": {"concurrency": {"repetitions": 1}},
        "runAfter": {},
        "actions": {
            "Download": fetch,
            "Verified": condition(
                check, {"Save_file": write, "Count_saved": count}, "Download"
            ),
        },
    }
    failed = {
        "Incomplete_batch": {
            "type": "Terminate",
            "inputs": {
                "runStatus": "Failed",
                "runError": {
                    "code": "IncompleteBatch",
                    "message": "Attachment verification failed. Inspect the restricted destination for partial writes.",
                },
            },
            "runAfter": {},
        }
    }
    return {
        "For_each_file": loop,
        "All_saved": condition(
            "equals(variables('saved'),length(body('Files')))",
            start(p)
            if pipeline(p)
            else {
                "Batch_complete": {
                    "type": "Compose",
                    "inputs": "Complete",
                    "runAfter": {},
                }
            },
            "For_each_file",
            failed,
        ),
    }


def inbox(p: dict) -> dict:
    g = p["guards"]
    recipients = (
        "not(empty(triggerBody()?['from']))"
        if g["senders"] == ["*"]
        else _member(g["senders"], "triggerBody()?['from']")
    )
    source = "coalesce(triggerBody()?['attachments'],json('[]'))"
    permitted = f"and({recipients},not(empty(triggerBody()?['id'])),greater(length({source}),0),lessOrEquals(length({source}),{g['max_files']}))"
    checks = {
        "Files": _query(source, "not(equals(item()?['isInline'],true))"),
        "Eligible": _query("body('Files')", _eligible(g, "item()"), "Files"),
        "Safe_batch": condition(
            "and(greater(length(body('Files')),0),equals(length(body('Eligible')),length(body('Files'))))",
            approval(p, _save(p)),
            "Eligible",
        ),
    }
    return {
        "Initialize_count": {
            "type": "InitializeVariable",
            "inputs": {"variables": [{"name": "saved", "type": "integer", "value": 0}]},
            "runAfter": {},
        },
        "Allowed_envelope": condition(permitted, checks, "Initialize_count"),
    }


def compile_draft(plan: dict, receipt: dict) -> dict:
    p = normalize(plan)
    verified(p, receipt)
    bindings = {}
    for role, logical in p["connections"].items():
        if role == "approvals" and not p["guards"]["approver"]:
            continue
        api = CONNECTORS[role]
        bindings[api] = {
            "runtimeSource": "embedded",
            "connection": {"connectionReferenceLogicalName": logical},
            "api": {"name": api},
        }
    definition = {
        "$schema": "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#",
        "contentVersion": "1.0.0.0",
        "parameters": {
            "$connections": {"defaultValue": {}, "type": "Object"},
            "$authentication": {"defaultValue": {}, "type": "SecureObject"},
        },
        "triggers": trigger(p),
        "actions": inbox(p) if mail(p) else approval(p, start(p)),
    }
    client = {
        "properties": {"connectionReferences": bindings, "definition": definition},
        "schemaVersion": "1.0.0.0",
    }
    return {
        "category": 5,
        "type": 1,
        "name": p["name"],
        "primaryentity": "none",
        "description": "Generated for review. Confirm connection scope and organizational policies before enabling.",
        "clientdata": json.dumps(client, separators=(",", ":")),
    }
