# Power Automate draft compiler

Prepare one of four cloud flows from a JSON plan. The CLI runs locally and has no deploy, login, email, upload or activation command. A reviewed export contains a Dataverse Web API create-request body. The resulting draft still needs a maker to check it in its actual tenant.

| Starter | Trigger | Effect after the flow is set up and turned on |
| --- | --- | --- |
| `mail` | New Outlook inbox message with attachments | Save eligible files in a fixed SharePoint folder |
| `pipeline` | Manual button | Request one Azure Data Factory pipeline run |
| `scheduled` | Every 1 to 168 hours | Request one run per occurrence |
| `mail-pipeline` | New Outlook inbox message with attachments | After every eligible file in a nonempty batch saves successfully, request one pipeline run |

## Start locally

From the source repository with Python 3.11 or newer, install the optional dependency and try the synthetic examples.

```sh
python -m pip install '.[flows]'
python examples/flow_demo.py
cd demo-output/flows
uwf check review.flow.json
uwf simulate review.flow.json pending.event.json
uwf simulate review.flow.json approved.event.json
uwf simulate review.flow.json blocked.event.json
uwf simulate review.flow.json mixed.event.json
```

The first simulation needs approval. The second predicts two saves and one pipeline start. The others block the batch. These are local decisions against synthetic metadata. An event's `approval` value cannot approve an export or a real run. Do not supply files, filenames, mail content or credentials as event data.

To make your own plan, choose a fresh filename. The following commands work from any private directory with `uwf` installed.

```sh
uwf init mail-pipeline --out intake.flow.json
uwf check intake.flow.json
uwf export intake.flow.json --out reviewed
uwf verify reviewed
```

The operator fills in the placeholder destinations, Dataverse logical connection reference names and review decisions at the terminal. Use the reference's logical name in your solution, never the login, password, bearer token, client secret or a webhook URL. When using a SharePoint site, specify the HTTPS site URL and a folder beginning with the existing library, such as `/Shared Documents/Intake`. The site grammar supports the commercial sharepoint.com sites and teams paths. A pipeline needs its subscription ID, resource group, factory and pipeline name. The pipeline must work with its default parameters. These fields are shown during review, so use a private terminal.

## Agent instructions

Give an agent the following instructions and the schema from `uwf schema`.

> Choose the narrowest starter. Use `uwf init` and edit only the documented plan fields. Leave private resource identifiers as placeholders for local entry. Never request tokens or real messages. Add relevant concerns if the process may involve personal, financial, regulated, external, production, sensitive or untrusted data. Run `uwf check` and present the relevant questions to the owner. Explain the destination, approval and failure behavior. Ask for explicit choices when scope is unclear. Use `uwf simulate` with synthetic metadata to demonstrate an allowed and a blocked case. Leave interactive export, exception decisions and activation to an authorized human. Never use terminal automation to answer the owner's prompts.

The structured check returns fixed questions and risk labels. It omits actual addresses and identifiers. The model can add `concerns` to increase scrutiny. The compiler also checks trigger type, declared environment and classification, and looks for sensitivity hints in names. It never scans a mailbox, document, or tenant to determine sensitivity. The heuristic can miss risks. A successful check means the plan has valid syntax. It does not grant authorization.

## Decisions and exceptions

- Select public, internal, confidential or restricted. The classification informs the review. It does not apply sensitivity labels to documents.
- Mail requires exact sender addresses, allowed extensions, a size limit in MiB and an attachment count. Defaults are PDF, XLSX and CSV, 5 MiB each, up to five attachments including inline items. The hard bounds are 25 MiB per file and 20 attachments. No blank sender list is accepted for export.
- Provide an approver address to put a [standard approval](https://learn.microsoft.com/en-us/connectors/approvals/) before downloading attachments or starting a pipeline. The notification includes a generic operation, environment label and run ID. Reassignment is disabled in the draft. Approvers should independently verify the request. Approving a draft and approving a run are separate decisions.
- Type `none` to omit per-run approval. When a risk signal is present this requires a specific exception. Other prompts cover all senders (`*`), an approver who is also an allowed sender, ZIP or XLSM, larger batches, schedules below six hours and a public classification that conflicts with risk signals.
- Accept each exception separately by typing the exact instruction and choosing a reason code. The choices are `isolated-test`, `equivalent-control` and `accepted-risk`. A reason is a local record, not proof of organizational permission. There is no global force option. Decline an exception or cancel the final fingerprint prompt to stop without exporting.
- The export command requires an interactive terminal. Exit code 2 indicates invalid input or a file error. Exit code 3 indicates cancellation or missing interactive review. Use a fresh output folder for each attempt.

A terminal prompt prevents accidental unattended export. It cannot authenticate a person or protect against software that controls the terminal, code or local files. Keep agent permissions limited. Apply tenant controls and independent change review for real deployments. Local overrides do not override organizational data policies, connector permissions or licensing.

## What leaves the mailbox

The [Outlook connector](https://learn.microsoft.com/en-us/connectors/office365/) trigger requests attachment metadata first. Sender filtering is repeated inside the flow. An allowed From address does not authenticate a sender. Enforce mail authentication and network protections independently. Outlook can skip protected, malformed or oversized messages.

Inline attachments are excluded from the files to save. A disallowed non-inline file blocks the entire batch before download. Attachments are fetched individually after the optional approval. The flow rechecks the ID, name, inline flag, extension, size and encoded byte count. The [SharePoint connector](https://learn.microsoft.com/en-us/connectors/sharepointonline/) receives the bytes, fixed destination and a random GUID filename with the allowed extension. No original filename, body or subject is used as a path or pipeline parameter. A file extension is not malware or content inspection. Use a restricted intake site, scanning and quarantine where appropriate.

The draft requests [secure input and output settings](https://learn.microsoft.com/en-us/power-automate/guidance/coding-guidelines/use-secure-inputs-outputs-triggers) on managed connector operations and data filters. Confirm what remains visible in run history, approval notifications, storage and downstream services. Secure history does not provide storage encryption, retention rules or access control.

The combined flow starts [Azure Data Factory](https://learn.microsoft.com/en-us/connectors/azuredatafactory/) only if the sequential save loop succeeds and the saved count matches the verified batch size. It sends only static pipeline identifiers. It does not wait for pipeline completion. The connector requires an appropriate license. Writes and starts request no automatic action retries. Partial files can remain after failures, and redelivery or overlapping schedules can still produce duplicates. Use downstream deduplication and check actual results before replaying.

## Export and deployment

The output directory contains `workflow.json`, its readable `definition.json`, `effective-plan.json`, `review.json` and local instructions. Keep the folder private. These files contain identifiers, addresses and business details. The review record contains hashes, time, signals, classification and exception codes. Verification rebuilds the definition and compares it with the local review. This detects accidental drift, not malicious replacement of the whole folder. Re-review after any edits.

An authorized maker can use the [Dataverse cloud flow creation API](https://learn.microsoft.com/en-us/power-automate/manage-flows-with-code) with `workflow.json`. This file is not a solution ZIP. Each successful create adds another draft. Microsoft documents that new flows created this way start off. Confirm the actual state, connection references, trigger filters, approval outcomes and access rules in a sandbox. The environment name in the plan is descriptive only. The authenticated API destination determines the actual environment.

Use Flow Checker. Test denial, revocation, timeouts, a disallowed file, a failed save, replay and successful delivery with synthetic data. Obtain authorization before activation. The compiler's tests cover local decisions and generated definitions. Tenant import, connector runtime behavior and security configuration require separate validation.
