# Enterprise AI File Workbench Design

Date: 2026-07-03

## Summary

Add a generic file workbench capability to `enterprise_ai_assistant`.

The workbench keeps the existing enterprise AI chat as the single user entry,
but lets a run use uploaded files, generate `xlsx` or `csv` outputs, perform
basic uploaded-template filling, and return temporary download links.

The first release prioritizes reliable generated-file delivery. It does not add
a separate file-workbench page, a reusable template library, or `docx` output.
When the assistant needs to include written explanation, it writes the
description into the generated `xlsx` or `csv`, for example in a summary sheet
or description cells.

## Goals

1. Keep one chat entry for asking questions, uploading files, and requesting
   output files.
2. Support generated `xlsx` and `csv` download files from either database
   queries, uploaded files, or both.
3. Support basic filling of an uploaded `.xlsx` template in the current chat.
4. Support uploaded-file comparison and difference output as `xlsx` or `csv`.
5. Return a 24-hour temporary download URL for every generated artifact.
6. Allow the agent to write scripts for open-ended file tasks, while constraining
   file access, execution, and output registration.
7. Keep the implementation generic. Do not hard-code Fuyou, ecommerce, or any
   customer-specific file format.

## Non-Goals

1. Do not build a separate file-workbench product page in the first release.
2. Do not build a template library or persistent reusable template management.
3. Do not support `docx` or PDF output in the first release.
4. Do not execute Office macros or uploaded executable content.
5. Do not guarantee complex Excel formula recalculation.
6. Do not add drag-and-drop field-mapping UI.
7. Do not support cross-session reuse of uploaded files.
8. Do not build a full audit replay UI in the first release.

## Selected Approach

Use a hybrid file workbench.

The core product surfaces are controlled by the service:

- upload registration;
- file manifest and preview;
- current-run workspace layout;
- generated artifact registration;
- download token creation and validation;
- artifact stream events;
- final answer output summary.

The agent may still write temporary scripts for open-ended file transformation
tasks. Those scripts must run only inside the current run workspace, can only
read registered inputs, and can only write registered outputs. This preserves
the flexibility that makes agent scripting useful while keeping file access and
download delivery controlled.

Rejected alternatives:

- **Pure free-form scripting**: fastest, but makes artifact delivery, security,
  and repeatability too fragile.
- **Only fixed file tools**: safer, but too rigid for natural-language file
  cleanup, matching, and multi-file transformation requests.

## User Entry And Routing

The existing enterprise AI chat remains the entry.

The service routes each message by capability rather than by separate product
mode. A run may need one or more capabilities:

```json
{
  "needs_database_query": true,
  "needs_uploaded_files": true,
  "needs_file_output": true,
  "needs_template_fill": false,
  "needs_diff_check": true
}
```

Routing rules:

1. If there are no uploaded files and the user only asks a business data
   question, default to the existing read-only database question-answering path.
2. If the user uploads files, include the file manifest in the run context.
3. If the user says download, export, generate Excel, generate CSV, report,
   template, fill, compare, reconcile, or difference, enable file-workbench
   tools.
4. If the user references both current-company data and uploaded files, use a
   mixed run: database query plus file workbench.
5. If the task is ambiguous and output would be destructive or expensive, ask
   the user to confirm the execution plan first.

## Workspace Layout

Each enterprise AI session already has an isolated workspace. Add a run-level
file layout under the existing session work directory:

```text
work/
  context.md
  question.md
  company_data_context.json
  tools/
    query.mjs
    file_manifest.json
    file_workbench.mjs
  inputs/
    <file_id>__<safe_original_filename>
  scripts/
    <agent generated scripts>
  results/
    intermediate json/csv summaries
  outputs/
    generated xlsx/csv artifacts
```

Only `inputs/`, `context.md`, `company_data_context.json`, and explicitly
generated query result files are readable by agent-written scripts. Only
`outputs/`, `results/`, and `scripts/` are writable.

## Upload Flow

The first release supports uploading files into the current chat/session.

Upload response fields:

```json
{
  "file_id": "uuid",
  "filename": "2026-06-taobao-bill.xlsx",
  "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "size_bytes": 123456,
  "role_hint": "source",
  "sheets": [
    {
      "name": "Sheet1",
      "row_count": 1000,
      "column_count": 18,
      "headers": ["订单号", "金额", "费用"],
      "sample_rows": []
    }
  ]
}
```

The upload service stores the file in the session input area and records a
manifest entry. The agent receives the manifest, not arbitrary filesystem
access.

Role hints are best-effort:

- `source`: normal uploaded data file;
- `template`: likely template file, inferred from filename or user wording;
- `unknown`: no strong hint.

The user can override the role in natural language, for example "这个是模板".

## Generated Artifact Flow

All generated files must go through artifact registration.

Flow:

```text
agent/tool writes outputs/file.xlsx
  -> service validates output path, size, type, and hash
  -> service stores file using local/OSS storage backend
  -> service creates enterprise_ai_artifact row
  -> service creates 24-hour download token
  -> stream artifact event to web
  -> web renders file card with download button
```

Artifact metadata should include:

- original generated filename;
- content type;
- file size;
- checksum/hash;
- session id;
- run id;
- producing tool or script path;
- input file ids used;
- output kind: `query_export`, `file_transform`, `template_fill`,
  `diff_output`, or `summary_output`;
- expiration time.

## Download Links

The first release uses temporary share links, not login-required links.

Rules:

1. Each generated artifact receives a random, unguessable token.
2. The token is valid for 24 hours.
3. The token is scoped to one artifact only.
4. Expired, revoked, or unknown tokens return 404 or 410 without leaking file
   paths.
5. Download responses set safe content headers and use the stored filename.
6. Local filesystem paths and OSS object keys are never shown to the user or
   agent final answer.

Example response to the UI:

```json
{
  "type": "artifact",
  "artifact_id": "uuid",
  "artifact_type": "file",
  "text": "6月店铺收入导出.xlsx",
  "payload": {
    "filename": "6月店铺收入导出.xlsx",
    "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "size_bytes": 234567,
    "download_url": "/api/enterprise-ai/artifacts/download/<token>",
    "expires_at": "2026-07-04T10:00:00+08:00"
  }
}
```

## File Tools

Add a controlled file toolset that the agent can call from the workspace.

Minimum first-release tools:

1. `inspect_files`
   - Reads the registered upload manifest.
   - Returns workbook/sheet/header/sample metadata.
2. `register_output`
   - Registers a file from `outputs/`.
   - Returns artifact metadata and download URL.
3. `export_rows`
   - Writes rows to `xlsx` or `csv`.
   - Supports a summary/description section in the same file.
4. `fill_xlsx_template_basic`
   - Copies an uploaded `.xlsx` template.
   - Fills simple areas by sheet name, headers, named cells, or placeholder
     strings.
   - Writes a new `.xlsx` file under `outputs/`.
5. `write_diff_output`
   - Writes difference details and a summary section into `xlsx` or `csv`.

The service may expose these tools as local scripts, internal HTTP calls, or a
small Node/Python wrapper. The important boundary is that tools operate on file
ids and output artifact ids, not arbitrary paths.

## Agent Scripting

Open-ended transformation remains agent-driven.

Allowed use cases:

- combine multiple uploaded files;
- normalize columns;
- infer and apply user-described matching keys;
- produce difference rows;
- reshape data for export;
- prepare rows for template filling.

Execution limits:

- scripts run only from `scripts/`;
- scripts read only `inputs/`, `results/`, and manifest files;
- scripts write only `results/` and `outputs/`;
- no network access;
- no dependency installation;
- no project source or `.env` access;
- no absolute paths outside the workspace.

Allowed Python libraries in the first release:

- standard library modules needed for file work, such as `csv`, `json`,
  `pathlib`, `datetime`, and `decimal`;
- `pandas`;
- `openpyxl`.

`python-docx` is not required for the first release because `docx` output is
out of scope.

## Template Fill V1

Only current-chat uploaded `.xlsx` templates are supported.

V1 behavior:

1. Never overwrite the uploaded template.
2. Preserve workbook structure and styles where possible.
3. Fill into existing sheets by one of these simple strategies:
   - replace placeholder strings such as `{{month}}`;
   - fill cells by named range when present;
   - append rows under a recognized header row;
   - fill a simple rectangular area selected by sheet name and start cell.
4. If multiple possible target areas exist, ask the user to confirm the plan.
5. Write explanation text into a summary sheet or designated description cells
   in the generated workbook.

Unsupported in V1:

- complex dynamic formulas;
- pivot table refresh;
- macro execution;
- cross-workbook links;
- hidden business rules not visible in the template or prompt.

## Plan Confirmation

Simple tasks execute directly.

Examples:

- "导出6月各店铺收入 Excel"
- "把这个 CSV 转成 Excel，并加一页汇总"
- "根据这两个文件按订单号找差异，输出差异表"

Complex tasks require a plan confirmation before generating final files.

Confirmation triggers:

- multiple source files plus template fill;
- multiple templates;
- multiple sheets with similar headers;
- unclear matching key;
- unclear amount/date semantics;
- low confidence in field mapping;
- user asks for financial reconciliation with missing tolerance rules.

The confirmation message should show:

- source files to use;
- template files to fill;
- matching keys;
- main transformations;
- output files to generate;
- assumptions and unresolved questions.

After user confirmation, the confirmed plan is written into the run context and
used for execution.

## Final Answer Contract

The final answer must not only say that a file was generated.

It must include:

1. what files were generated;
2. what data range and input files were used;
3. key row counts, totals, or difference counts;
4. important assumptions or missing information;
5. the download link cards via artifact events;
6. the link expiration time, normally 24 hours.

If explanation text is needed as part of the output, it should also be written
inside the generated `xlsx` or `csv`, not as a separate `docx`.

## Frontend Behavior

The chat UI adds upload support for enterprise AI messages and renders artifact
cards from stream events.

File card fields:

- filename;
- file type;
- size;
- expiration time;
- download button;
- expired state.

Uploaded files should appear in the composer or conversation context so users
can see what the next prompt will reference.

## Storage And Persistence

Reuse existing local/OSS storage patterns where practical, but add
enterprise-AI-specific artifact metadata and token handling.

Required persistence:

- uploaded input file manifest;
- generated artifact metadata;
- download token hash, expiry, and artifact id;
- optional script and transformation metadata for troubleshooting.

The `enterprise_ai_artifact` table already exists as a starting point. The
implementation may extend it or add a companion token table. Token values should
not be stored in plaintext.

## Security Requirements

1. Prompt instructions are not a security boundary.
2. Tool permission checks must enforce workspace-only reads and writes.
3. Generated outputs must be registered before becoming downloadable.
4. Tokens must be high entropy, single-artifact scoped, and hashed at rest.
5. Expired tokens must not reveal whether the artifact still exists.
6. Uploaded `.xlsx` files are treated as data/templates only. Macros are never
   executed.
7. Generated file size and upload file size limits must be enforced.
8. Error messages must not expose absolute local paths, secrets, or object-store
   keys.

## Testing Strategy

Unit tests:

- route classification for query-only, file-only, template-fill, diff, and
  mixed tasks;
- upload manifest generation for CSV and XLSX;
- workspace path validation;
- artifact token creation, expiry, and download rejection;
- output registration rejects files outside `outputs/`;
- basic template fill preserves workbook and writes new output;
- CSV/XLSX export includes summary/description content.

Integration tests:

- upload file, request CSV/XLSX output, receive artifact event and download
  link;
- query-only export creates a file without uploaded inputs;
- uploaded template fill creates a downloadable XLSX;
- expired token cannot download;
- agent script cannot read outside workspace.

Manual UAT:

- ask for a normal business number without files and confirm existing question
  answering still works;
- upload one source file and ask for an Excel summary;
- upload two files and ask for a difference output;
- upload one template and one source file and ask for basic filling;
- verify generated links expire after 24 hours.

## Rollout Plan

1. Add artifact download token model and endpoint.
2. Add upload-to-session file manifest support.
3. Add output registration and artifact stream event payload.
4. Add fixed export tools for `csv` and `xlsx`.
5. Add basic `.xlsx` template fill.
6. Expand agent context and tool permissions for `inputs/` and `outputs/`.
7. Add plan-confirmation path for complex tasks.
8. Add frontend upload and artifact download cards.

This order keeps the first useful slice small: a query can generate a
downloadable `xlsx` before the more complex upload and template features are
complete.
