import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

import { renderRiskPlanContext, writeRiskPlanFile } from '../answerTrust/riskPlanWriter.js';
import { DEFAULT_DIFF_POLICY, type AnswerRiskPlan } from '../answerTrust/types.js';
import type { CompanyDataContextPack } from '../context/companyDataContextTypes.js';
import type { SessionWorkspace } from './workspace.js';

export interface WriteSessionContextInput {
  workspace: SessionWorkspace;
  question: string;
  internalUrl?: string;
  companyDataContext?: {
    markdown: string;
    json: CompanyDataContextPack | null;
  };
  riskPlan?: AnswerRiskPlan | null;
  enumerationFactsMarkdown?: string | null;
}

const CONTEXT_MD = `# Tally Enterprise AI Context

You can analyze only the current company.

Use SQL aggregation first. Query only the \`enterprise_ai\` schema views:

- \`enterprise_ai.data_source_datasets\`
- \`enterprise_ai.dataset_collection_records\`
- \`enterprise_ai.browser_collection_records\`
- \`enterprise_ai.recon_period_rollup\`
- \`enterprise_ai.canonical_recon_line\`

# Readonly View Schema

Use these exact columns. Do not invent columns.

- \`enterprise_ai.data_source_datasets\`: \`id\`, \`dataset_name\`, \`dataset_code\`, \`resource_key\`, \`business_object_type\`, \`grain\`, \`health_status\`, \`status\`, \`schema_summary\`, \`meta\`, \`updated_at\`.
- \`enterprise_ai.dataset_collection_records\`: \`dataset_id\`, \`dataset_code\`, \`resource_key\`, \`biz_date\` (varchar), \`item_key\`, \`item_key_values\`, \`payload\`, \`record_status\`, \`latest_seen_at\`, \`updated_at\`.
- \`enterprise_ai.browser_collection_records\`: \`dataset_id\`, \`dataset_code\`, \`resource_key\`, \`shop_id\`, \`playbook_id\`, \`biz_date\` (date), \`item_key\`, \`item_key_values\`, \`payload\`, \`record_status\`, \`captured_at\`, \`updated_at\`.
- \`enterprise_ai.recon_period_rollup\`: \`domain\`, \`plan_code\`, \`plan_name_snapshot\`, \`recon_type\`, \`biz_date\`, \`receivable_amount_total\`, \`refund_amount_total\`, \`net_receivable_amount_total\`, \`settled_amount_total\`, \`net_deduction_total\`, \`diff_amount_total\`, \`cohort_order_count\`, \`updated_at\`.
- \`enterprise_ai.canonical_recon_line\`: \`domain\`, \`plan_code\`, \`plan_name_snapshot\`, \`recon_type\`, \`biz_date\`, \`order_no\`, \`channel\`, \`receivable_amount\`, \`settled_amount\`, \`refund_amount\`, \`diff_amount\`, \`match_status\`, \`order_status\`, \`updated_at\`.

Important: \`dataset_collection_records\` and \`browser_collection_records\` do not have \`dataset_name\`. First resolve the \`dataset_id\`(s) with a small query on \`data_source_datasets\` (see below), then filter the collection views by \`dataset_id\`. Do NOT JOIN \`dataset_name\` against the full collection tables.

Performance rules (CRITICAL — violating these makes a single query take 30s+ and the whole run times out):

- \`dataset_collection_records\` has millions of rows. ALWAYS filter by \`dataset_id\` AND \`biz_date\` so the query uses the index \`(company_id, dataset_id, biz_date)\`.
- \`dataset_collection_records.biz_date\` is **varchar** in \`'YYYY-MM-DD'\` form. Compare it as a STRING: \`biz_date >= '2026-06-01' AND biz_date < '2026-07-01'\`. NEVER write \`biz_date::date\` — casting varchar to date disables the index and forces a full 3M-row scan (~34s).
- \`browser_collection_records.biz_date\` is **date**. Compare directly: \`biz_date >= '2026-06-01' AND biz_date < '2026-07-01'\`.
- Apply \`regexp_replace\` amount cleaning only AFTER rows are narrowed by \`dataset_id\` + \`biz_date\`, never on the whole table.
- A dataset's rows live in exactly one of the two collection views. If unsure which, UNION both views but keep the \`dataset_id\` + \`biz_date\` filter on each side so both stay on the index.
- NEVER search for a field or value across all rows with \`payload::text ILIKE '%...%'\` — it full-scans 3M rows and times out (60s). To discover WHICH dataset holds a metric (成本/税费/费用/收入 etc.), read the "Company Data Context" section below and \`data_source_datasets\` (\`dataset_name\`, \`schema_summary\`, \`meta\`) — these are small. To see one dataset's payload keys, LIMIT the rows FIRST, then expand keys: \`SELECT DISTINCT jsonb_object_keys(payload) FROM (SELECT payload FROM enterprise_ai.dataset_collection_records WHERE dataset_id = 'X' LIMIT 100) s\`. Do NOT put \`DISTINCT jsonb_object_keys(payload)\` directly on the dataset — it expands every matching row (100k+) before de-duping and is slow. If a needed metric (e.g. 成本) is not present in any dataset, say it is not connected instead of scanning for it.

Business fields from browser/dataset collection rows are inside \`payload\` JSONB. Use \`payload->>'买家实付金额'\`, \`payload->>'订单实际金额（元）'\`, \`payload->>'退款金额（元）'\`, \`payload->>'订单状态'\`, \`payload->>'业务大类'\`, \`payload->>'账单大类'\` and similar keys after checking samples. Clean string amounts before numeric aggregation:

\`\`\`sql
CASE
  WHEN regexp_replace(payload->>'买家实付金额', '[^0-9.-]', '', 'g') ~ '^-?\\d+(\\.\\d+)?$'
  THEN regexp_replace(payload->>'买家实付金额', '[^0-9.-]', '', 'g')::numeric
  ELSE 0
END
\`\`\`

Useful query patterns:

\`\`\`sql
SELECT id, dataset_name, business_object_type, grain, health_status, status
FROM enterprise_ai.data_source_datasets
WHERE dataset_name ILIKE '%店铺订单%' OR dataset_name ILIKE '%收支%'
ORDER BY dataset_name
LIMIT 100
\`\`\`

\`\`\`sql
SELECT d.dataset_name, r.biz_date, r.payload
FROM enterprise_ai.browser_collection_records r
JOIN enterprise_ai.data_source_datasets d ON d.id = r.dataset_id
WHERE d.dataset_name ILIKE '%收支%'
ORDER BY r.biz_date DESC
LIMIT 5
\`\`\`

For 店铺订单 vs 收支明细收入核对: first resolve the two \`dataset_id\`s, then aggregate each side filtered by \`dataset_id\` + string \`biz_date\` (index-only, ~0.5s vs ~34s for the naive full-scan version).

Step 1 — resolve dataset ids (small, fast):

\`\`\`sql
SELECT id, dataset_name FROM enterprise_ai.data_source_datasets
WHERE dataset_name ILIKE '%店铺订单%' OR dataset_name ILIKE '%收支%';
\`\`\`

Step 2 — aggregate both anchors over the SAME date window, filtering by \`dataset_id\` (substitute the ids from step 1). A dataset lives in one collection view; UNION both but keep the \`dataset_id\` + \`biz_date\` filter on each side so both use the index:

\`\`\`sql
WITH order_amount AS (
  SELECT COALESCE(SUM(
    CASE
      WHEN regexp_replace(payload->>'买家实付金额', '[^0-9.-]', '', 'g') ~ '^-?\\d+(\\.\\d+)?$'
      THEN regexp_replace(payload->>'买家实付金额', '[^0-9.-]', '', 'g')::numeric
      ELSE 0
    END
  ), 0) AS amount, count(*) AS row_count
  FROM (
    SELECT payload FROM enterprise_ai.dataset_collection_records
    WHERE dataset_id = 'ORDER_DATASET_ID' AND record_status <> 'deleted'
      AND biz_date >= '2026-06-01' AND biz_date < '2026-07-01'
    UNION ALL
    SELECT payload FROM enterprise_ai.browser_collection_records
    WHERE dataset_id = 'ORDER_DATASET_ID' AND record_status <> 'deleted'
      AND biz_date >= '2026-06-01' AND biz_date < '2026-07-01'
  ) o
  WHERE COALESCE(payload->>'订单状态', '') ILIKE '%交易成功%'
),
bill_amount AS (
  SELECT COALESCE(SUM(
    CASE
      WHEN regexp_replace(payload->>'订单实际金额（元）', '[^0-9.-]', '', 'g') ~ '^-?\\d+(\\.\\d+)?$'
      THEN regexp_replace(payload->>'订单实际金额（元）', '[^0-9.-]', '', 'g')::numeric
      ELSE 0
    END
  ), 0) AS amount, count(*) AS row_count
  FROM (
    SELECT payload FROM enterprise_ai.dataset_collection_records
    WHERE dataset_id = 'BILL_DATASET_ID' AND record_status <> 'deleted'
      AND biz_date >= '2026-06-01' AND biz_date < '2026-07-01'
    UNION ALL
    SELECT payload FROM enterprise_ai.browser_collection_records
    WHERE dataset_id = 'BILL_DATASET_ID' AND record_status <> 'deleted'
      AND biz_date >= '2026-06-01' AND biz_date < '2026-07-01'
  ) b
  WHERE COALESCE(payload->>'业务大类', '') = '交易货款'
    AND COALESCE(payload->>'账单大类', '') = '货款收入'
)
SELECT
  order_amount.amount AS order_revenue,
  bill_amount.amount AS bill_revenue,
  bill_amount.amount - order_amount.amount AS diff
FROM order_amount CROSS JOIN bill_amount
\`\`\`

For key numbers, execute SQL or Python and save the result under \`results/\`.

Use the "Company Data Context" section below as the first map of available current-company data. It is guidance, not the only data boundary. If the user asks for data not listed there, do bounded exploration through the readonly query tool.

Final answers must include: direct answer, time range, data cutoff, calculation basis, missing data/dimensions, and a short calculation explanation.
Do not only say that results were saved to a file. Present the key conclusions and numbers directly in the final answer.
Answer as a business assistant. Do not mention internal table names, schema names, scripts directories, Bash, query tools, collection task IDs, or other low-level runtime details.
During execution, short concrete progress updates must start with "过程：". The final business answer must start with "最终答案：".

Profit-style answers must be scoped to the connected data. If full cost, labor, promotion, tax, allocation, bank, logistics, or platform-fee inputs are missing, say which inputs are missing instead of presenting connected-scope results as full net profit.

# Reconciliation Capability

Use \`tools/recon.mjs\` for configured internal reconciliation schemes.
First list schemes and match the user's request by shop/platform/channel/business口径. Then check readiness for the exact requested date range before running a scheme. Run only if readiness is complete.
Do not trigger collection. The reconciliation tool always skips collection; do not ask it to collect missing data, and do not invent one-off reconciliation logic when no configured scheme matches.
If a reconciliation tool result includes business_message, use that business-safe message as the final answer basis instead of exposing raw tool payload fields.
Do not mention queue IDs or internal execution identifiers in the final answer.

# File Workbench

Uploaded files are listed in tools/file_manifest.json and stored under inputs/.
Generated files must be written under outputs/ and registered through tools/file_workbench.mjs before being mentioned as downloadable.
Use xlsx or csv outputs only. If written explanation is needed, put it in a summary sheet or description rows inside the generated xlsx/csv.
When the user asks to export a query/result table to Excel or CSV without an uploaded template, do not only render a Markdown table. Build a JSON export spec under scripts/, then run:
\`node tools/file_workbench.mjs export-rows scripts/export_rows.json\`
Export spec shape:
\`\`\`json
{
  "format": "xlsx",
  "filename": "经营数据汇总.xlsx",
  "description": "本文件的数据口径、时间范围和缺失项说明",
  "rows": [
    { "店铺": "示例店铺", "订单数": 10, "销售额": 1000 }
  ]
}
\`\`\`
For uploaded xlsx templates, inspect tools/file_manifest.json first; sheet previews may include previewRows.
For uploaded source csv/xlsx files, use the file workbench read-rows helper to extract rows; do not try to Read binary xlsx files directly.
If the template has {{placeholders}}, use fillXlsxTemplateBasic.
For a structured blank xlsx template without placeholders, do NOT write a custom ExcelJS script. Build a JSON fill plan under scripts/, then run:
\`node tools/file_workbench.mjs fill-template-plan scripts/template_fill_plan.json\`
The service executes the fill plan to preserve the uploaded workbook layout and register the output as a downloadable artifact.
Fill plan shape:
\`\`\`json
{
  "plan_version": 1,
  "risk_level": "low",
  "requires_confirmation": false,
  "target": {
    "template_relative_path": "inputs/<uploaded-template-safe-name>.xlsx",
    "output_filename": "整理结果.xlsx"
  },
  "operations": [
    {
      "type": "append_rows",
      "sheet_name": "账单",
      "start_row": 4,
      "style_source_row": 4,
      "mappings": [
        { "target_header": "店铺", "source_key": "shop_name" },
        { "target_header": "金额", "source_key": "amount" }
      ],
      "rows": [
        { "shop_name": "万游", "amount": 100 }
      ]
    }
  ],
  "audit": {
    "source_summary": "本次整理使用的数据来源",
    "date_range": "本次数据时间范围",
    "shop_scope": "本次店铺范围",
    "basis": "按模板字段整理",
    "missing_inputs": []
  }
}
\`\`\`
Use "fill_cells" operations only for explicit fixed cells such as report month/shop name. Use "append_rows" for detail tables under detected headers.
Simple export or comparison tasks may execute directly. For complex tasks involving multiple source files plus template fill, multiple templates, unclear matching keys, unclear amount/date semantics, low-confidence field mapping, or a fill plan with requires_confirmation=true, first reply with an execution plan and ask the user to confirm before generating final files.
`;

const QUERY_TOOL = `import { pathToFileURL } from 'node:url';

export async function query(sql, params = []) {
  const response = await fetch(\`\${process.env.ENTERPRISE_AI_INTERNAL_URL}/internal/query\`, {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
      authorization: \`Bearer \${process.env.ENTERPRISE_AI_SESSION_TOKEN}\`,
    },
    body: JSON.stringify({
      session_id: process.env.ENTERPRISE_AI_SESSION_ID,
      sql,
      params,
    }),
  });

  const data = await response.json();
  if (!response.ok || !data.success) {
    throw new Error(data.error || 'Query failed');
  }
  return data.result;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const args = process.argv.slice(2);
  const sql = (args[0] === '--sql' ? args.slice(1) : args).join(' ').trim();
  if (!sql) {
    console.error('Usage: node tools/query.mjs [--sql] "<SQL>"');
    process.exit(2);
  }

  query(sql)
    .then((result) => {
      console.log(JSON.stringify(result, null, 2));
    })
    .catch((error) => {
      console.error(error instanceof Error ? error.message : String(error));
      process.exit(1);
    });
}
`;

const RECON_TOOL = `import { pathToFileURL } from 'node:url';

async function call(path, { method = 'POST', body } = {}) {
  const response = await fetch(\`\${process.env.ENTERPRISE_AI_INTERNAL_URL}\${path}\`, {
    method,
    headers: {
      ...(body ? { 'content-type': 'application/json' } : {}),
      authorization: \`Bearer \${process.env.ENTERPRISE_AI_SESSION_TOKEN}\`,
    },
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  const data = await response.json();
  if (!response.ok || !data.success) {
    throw new Error(data.error || 'Reconciliation call failed');
  }
  return data.result;
}

function sessionQuery() {
  return new URLSearchParams({
    session_id: process.env.ENTERPRISE_AI_SESSION_ID || '',
  }).toString();
}

export const recon = {
  listSchemes: () => call(\`/internal/capabilities/recon/schemes?\${sessionQuery()}\`, {
    method: 'GET',
  }),
  checkReadiness: (input) => call('/internal/capabilities/recon/check-readiness', {
    body: {
      session_id: process.env.ENTERPRISE_AI_SESSION_ID,
      scheme_code: input.scheme_code,
      date_range: input.date_range,
    },
  }),
  runScheme: (input) => call('/internal/capabilities/recon/run-scheme', {
    body: {
      session_id: process.env.ENTERPRISE_AI_SESSION_ID,
      scheme_code: input.scheme_code,
      date_range: input.date_range,
      run_id: input.run_id || process.env.ENTERPRISE_AI_RUN_ID,
      ...(input.question ? { question: input.question } : {}),
    },
  }),
  getRun: (input) => call(
    \`/internal/capabilities/recon/runs/\${encodeURIComponent(input.run_id)}?\${sessionQuery()}\`,
    { method: 'GET' },
  ),
};

function parseJsonArg(raw) {
  if (!raw) {
    return {};
  }
  return JSON.parse(raw);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const command = process.argv[2];
  const input = parseJsonArg(process.argv[3]);
  const commands = {
    'list-schemes': () => recon.listSchemes(),
    'check-readiness': () => recon.checkReadiness(input),
    'run-scheme': () => recon.runScheme(input),
    'get-run': () => recon.getRun(input),
  };
  const run = commands[command];
  if (!run) {
    console.error('Usage: node tools/recon.mjs <list-schemes|check-readiness|run-scheme|get-run> [json]');
    process.exit(2);
  }
  run()
    .then((result) => console.log(JSON.stringify(result, null, 2)))
    .catch((error) => {
      console.error(error instanceof Error ? error.message : String(error));
      process.exit(1);
    });
}
`;

const FILE_WORKBENCH_TOOL = `import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';

async function call(path, body) {
  const response = await fetch(\`\${process.env.ENTERPRISE_AI_INTERNAL_URL}\${path}\`, {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
      authorization: \`Bearer \${process.env.ENTERPRISE_AI_SESSION_TOKEN}\`,
    },
    body: JSON.stringify({
      session_id: process.env.ENTERPRISE_AI_SESSION_ID,
      run_id: process.env.ENTERPRISE_AI_RUN_ID,
      ...body,
    }),
  });
  const data = await response.json();
  if (!response.ok || !data.success) {
    throw new Error(data.error || 'File workbench call failed');
  }
  return data;
}

export const fileWorkbench = {
  inspectFiles: () => call('/internal/files/inspect', {}),
  readRows: (input) => call('/internal/files/read-rows', input),
  exportRows: (input) => call('/internal/files/export-rows', input),
  fillXlsxTemplateBasic: (input) => call('/internal/files/fill-xlsx-template-basic', input),
  fillXlsxTemplatePlan: (input) => call('/internal/files/fill-xlsx-template-plan', input),
  registerOutput: (input) => call('/internal/artifacts/register', input),
  fillAndRegisterXlsxTemplatePlan: async (input) => {
    const fill = await call('/internal/files/fill-xlsx-template-plan', input);
    const register = await call('/internal/artifacts/register', {
      relative_output_path: fill.output.relativePath,
      output_kind: 'template_fill',
    });
    return { ...fill, artifact: register.artifact };
  },
};

function validatePlanPath(planPath) {
  const value = String(planPath || '').trim();
  if (!value || value.startsWith('/') || value.includes('..') || !/^(scripts|results)\\//.test(value)) {
    throw new Error('fill plan must be a JSON file under scripts/ or results/');
  }
  return value;
}

function validateExportSpecPath(specPath) {
  const value = String(specPath || '').trim();
  if (!value || value.startsWith('/') || value.includes('..') || !/^(scripts|results)\\//.test(value)) {
    throw new Error('export spec must be a JSON file under scripts/ or results/');
  }
  return value;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const command = process.argv[2];
  if (command === 'inspect-files') {
    fileWorkbench.inspectFiles()
      .then((result) => console.log(JSON.stringify(result, null, 2)))
      .catch((error) => {
        console.error(error instanceof Error ? error.message : String(error));
        process.exit(1);
      });
  } else if (command === 'read-rows') {
    const [relativePath, sheetName, maxRows] = process.argv.slice(3);
    if (!relativePath) {
      console.error('Usage: node tools/file_workbench.mjs read-rows <inputs 下文件路径> [sheet_name] [max_rows]');
      process.exit(2);
    }
    fileWorkbench.readRows({
      relative_path: relativePath,
      ...(sheetName ? { sheet_name: sheetName } : {}),
      ...(maxRows ? { max_rows: Number(maxRows) } : {}),
    })
      .then((result) => console.log(JSON.stringify(result, null, 2)))
      .catch((error) => {
        console.error(error instanceof Error ? error.message : String(error));
        process.exit(1);
      });
  } else if (command === 'export-rows') {
    const specPath = process.argv[3];
    Promise.resolve(validateExportSpecPath(specPath))
      .then((safePath) => readFile(safePath, 'utf-8'))
      .then((raw) => fileWorkbench.exportRows(JSON.parse(raw)))
      .then(async (result) => {
        const register = await fileWorkbench.registerOutput({
          relative_output_path: result.output.relativePath,
          output_kind: 'query_export',
        });
        return { ...result, artifact: register.artifact };
      })
      .then((result) => console.log(JSON.stringify(result, null, 2)))
      .catch((error) => {
        console.error(error instanceof Error ? error.message : String(error));
        process.exit(1);
      });
  } else if (command === 'fill-template-plan') {
    const planPath = process.argv[3];
    Promise.resolve(validatePlanPath(planPath))
      .then((safePath) => readFile(safePath, 'utf-8'))
      .then((raw) => fileWorkbench.fillAndRegisterXlsxTemplatePlan(JSON.parse(raw)))
      .then((result) => console.log(JSON.stringify(result, null, 2)))
      .catch((error) => {
        console.error(error instanceof Error ? error.message : String(error));
        process.exit(1);
      });
  } else if (command === 'register-output') {
    const [relativeOutputPath, outputKind] = process.argv.slice(3);
    if (!relativeOutputPath) {
      console.error('Usage: node tools/file_workbench.mjs register-output <outputs 下文件名> [output_kind]');
      process.exit(2);
    }
    fileWorkbench.registerOutput({
      relative_output_path: relativeOutputPath,
      output_kind: outputKind || 'file_transform',
    })
      .then((result) => console.log(JSON.stringify(result, null, 2)))
      .catch((error) => {
        console.error(error instanceof Error ? error.message : String(error));
        process.exit(1);
      });
  } else {
    console.error('Usage: node tools/file_workbench.mjs <inspect-files|read-rows|export-rows|fill-template-plan|register-output>');
    process.exit(2);
  }
}
`;

export async function writeSessionContext(input: WriteSessionContextInput): Promise<void> {
  const toolsDir = join(input.workspace.workDir, 'tools');
  await mkdir(toolsDir, { recursive: true });
  const riskPlan = input.riskPlan ?? defaultRiskPlan();

  const companyContextMarkdown = input.companyDataContext?.markdown?.trim()
    ? `\n\n${input.companyDataContext.markdown.trim()}\n`
    : '\n\n# Company Data Context\n\n公司数据上下文暂不可用。请通过只读数据目录做有限探索，并说明数据上下文未刷新成功。\n';

  const factsMarkdown = input.enumerationFactsMarkdown?.trim()
    ? `\n\n${input.enumerationFactsMarkdown.trim()}\n`
    : '';

  await Promise.all([
    writeFile(
      join(input.workspace.workDir, 'context.md'),
      `${CONTEXT_MD}${companyContextMarkdown}${factsMarkdown}\n\n${renderRiskPlanContext(riskPlan)}\n`,
      'utf-8',
    ),
    writeFile(join(input.workspace.workDir, 'question.md'), buildQuestionMd(input.question), 'utf-8'),
    writeFile(join(toolsDir, 'query.mjs'), QUERY_TOOL, 'utf-8'),
    writeFile(join(toolsDir, 'recon.mjs'), RECON_TOOL, 'utf-8'),
    writeFile(join(toolsDir, 'file_workbench.mjs'), FILE_WORKBENCH_TOOL, 'utf-8'),
    // 首个问题前就位空 manifest；已有上传时绝不能覆盖（wx + EEXIST 容忍）。
    writeFile(
      join(toolsDir, 'file_manifest.json'),
      JSON.stringify({ version: 1, files: [] }, null, 2),
      { flag: 'wx' },
    ).catch((error: NodeJS.ErrnoException) => {
      if (error.code !== 'EEXIST') throw error;
    }),
    writeFile(
      join(input.workspace.workDir, 'company_data_context.json'),
      JSON.stringify(input.companyDataContext?.json ?? null, null, 2),
      'utf-8',
    ),
    writeRiskPlanFile({
      workspace: input.workspace,
      riskPlan,
    }),
  ]);
}

function buildQuestionMd(question: string): string {
  return `# User Question

${question.trim()}
`;
}

function defaultRiskPlan(): AnswerRiskPlan {
  return {
    riskLevel: 'low',
    topic: 'general',
    defaultDateBasis: 'settlement',
    analysisScope: {
      dateRange: null,
      dateBasis: 'settlement',
      scopeConfidence: 'unbounded',
      shopFilter: null,
      notes: ['未生成风险计划'],
    },
    requiredChecks: [],
    diffPolicy: DEFAULT_DIFF_POLICY,
    reasons: ['未启用自动交叉校验'],
  };
}
