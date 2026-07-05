import { createHmac } from 'node:crypto';
import { parse } from 'pgsql-ast-parser';

export interface QueryGateway {
  runReadonlyQuery(input: {
    companyId: string;
    sql: string;
    params?: unknown[];
    maxRows?: number;
    statementTimeoutMs?: number;
  }): Promise<ReadonlyQueryResult>;
}

export interface ReadonlyQueryResult {
  columns: string[];
  rows: Record<string, unknown>[];
  rowCount: number;
  truncated: boolean;
}

export interface QueryGatewayConfig {
  statementTimeoutMs: number;
  maxResultRows: number;
  companyContextSecret: string;
}

interface QueryResult<T> {
  rows: T[];
  fields?: Array<{ name: string }>;
  rowCount?: number | null;
}

interface PoolClientLike {
  query<T = Record<string, unknown>>(sql: string, params?: unknown[]): Promise<QueryResult<T>>;
  release(): void;
}

interface PoolLike {
  connect(): Promise<PoolClientLike>;
}

interface Token {
  type: 'identifier' | 'string' | 'number' | 'symbol';
  value: string;
}

const ALLOWED_RELATIONS = new Set([
  'enterprise_ai.data_source_datasets',
  'enterprise_ai.dataset_collection_records',
  'enterprise_ai.browser_collection_records',
  'enterprise_ai.recon_period_rollup',
  'enterprise_ai.canonical_recon_line',
]);

const ALLOWED_UNQUALIFIED_RELATIONS = new Set(
  Array.from(ALLOWED_RELATIONS, (relation) => relation.split('.')[1]),
);

const ALLOWED_FUNCTIONS = new Set([
  'abs',
  'avg',
  'ceil',
  'ceiling',
  'coalesce',
  'concat',
  'concat_ws',
  'count',
  'date',
  'date_part',
  'date_trunc',
  'extract',
  'floor',
  'greatest',
  'jsonb_array_elements',
  'jsonb_array_elements_text',
  'jsonb_extract_path_text',
  'least',
  'length',
  'left',
  'lower',
  'max',
  'min',
  'numeric',
  'nullif',
  'regexp_replace',
  'replace',
  'round',
  'sum',
  'timestamp',
  'timestamptz',
  'to_char',
  'trim',
  'upper',
]);

const DISALLOWED_STATEMENT_KEYWORDS = new Set([
  'alter',
  'analyze',
  'call',
  'copy',
  'create',
  'delete',
  'do',
  'drop',
  'grant',
  'insert',
  'revoke',
  'truncate',
  'update',
  'vacuum',
]);
const DISALLOWED_AST_NODE_TYPES = new Set(
  Array.from(DISALLOWED_STATEMENT_KEYWORDS).filter((keyword) => keyword !== 'call'),
);

const FUNCTION_DENYLIST = new Set(['set_config', 'current_setting']);
const BLOCKED_SCHEMAS = new Set(['public', 'pg_catalog', 'information_schema']);

export class QueryGatewayError extends Error {
  constructor(
    public readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = 'QueryGatewayError';
  }
}

export class ReadonlyQueryGateway implements QueryGateway {
  constructor(
    private readonly pool: PoolLike,
    private readonly config: QueryGatewayConfig,
  ) {}

  async runReadonlyQuery(input: {
    companyId: string;
    sql: string;
    params?: unknown[];
    maxRows?: number;
    statementTimeoutMs?: number;
  }): Promise<ReadonlyQueryResult> {
    await validateReadonlySql(input.sql);

    const maxRows = normalizeMaxRows(input.maxRows, this.config.maxResultRows);
    const fetchRows = maxRows + 1;
    // Callers may request a shorter server-side timeout than the global cap
    // (e.g. the trust gate wants ~3s so an abandoned anchor query is killed and
    // its pool connection released promptly instead of running the full cap).
    const configTimeoutMs = normalizePositiveInteger(this.config.statementTimeoutMs, 60000);
    const statementTimeoutMs =
      input.statementTimeoutMs !== undefined
        ? Math.min(normalizePositiveInteger(input.statementTimeoutMs, configTimeoutMs), configTimeoutMs)
        : configTimeoutMs;
    const companySig = signCompanyContext(input.companyId, this.config.companyContextSecret);
    const client = await this.pool.connect();

    try {
      await client.query('BEGIN READ ONLY');
      await client.query(`SET LOCAL statement_timeout = '${statementTimeoutMs}ms'`);
      await client.query("SELECT set_config('app.company_id', $1, true)", [input.companyId]);
      await client.query("SELECT set_config('app.company_id_sig', $1, true)", [companySig]);
      await client.query('SET LOCAL search_path = enterprise_ai');

      const result = await client.query<Record<string, unknown>>(
        `SELECT * FROM (\n${input.sql}\n) enterprise_ai_query_result LIMIT ${fetchRows}`,
        input.params ?? [],
      );

      await client.query('COMMIT');

      const rawRows = result.rows ?? [];
      const rows = rawRows.slice(0, maxRows);
      return {
        columns: resolveColumns(result, rows),
        rows,
        rowCount: rows.length,
        truncated: rawRows.length > maxRows,
      };
    } catch (error) {
      await rollbackQuietly(client);
      console.error('enterprise_ai readonly query failed', {
        error: error instanceof Error ? error.message : String(error),
        sqlPreview: previewSql(input.sql),
      });
      throw new QueryGatewayError(
        'readonly_query_failed',
        '当前查询超出企业 AI 助手允许的只读数据范围',
      );
    } finally {
      client.release();
    }
  }
}

export function signCompanyContext(companyId: string, secret: string): string {
  return createHmac('sha256', secret).update(companyId).digest('hex');
}

export async function validateReadonlySql(sql: string): Promise<void> {
  const trimmed = sql.trim();
  if (!trimmed) {
    throw new QueryGatewayError('invalid_sql', 'SQL is required');
  }
  if (hasSemicolonOutsideString(trimmed)) {
    throw new QueryGatewayError('invalid_sql', 'Only a single SELECT statement is allowed');
  }
  const tokens = tokenizeSql(trimmed);
  const identifiers = tokens.filter((token) => token.type === 'identifier');
  const firstIdentifier = identifiers[0]?.value.toLowerCase();
  if (firstIdentifier !== 'select' && firstIdentifier !== 'with') {
    throw new QueryGatewayError('invalid_sql', 'Only SELECT statements are allowed');
  }

  const cteNames = collectCteNames(tokens);
  validateWithPgsqlAstParser(trimmed, cteNames);
}

function validateWithPgsqlAstParser(sql: string, cteNames: Set<string>): void {
  let statements: unknown[];
  try {
    statements = parse(sql);
  } catch {
    throw new QueryGatewayError('invalid_sql', 'SQL syntax is invalid');
  }

  if (statements.length !== 1) {
    throw new QueryGatewayError('invalid_sql', 'Only a single SELECT statement is allowed');
  }

  const statement = statements[0];
  const statementType = getNodeType(statement);
  if (statementType !== 'select' && statementType !== 'with') {
    throw new QueryGatewayError('invalid_sql', 'Only SELECT statements are allowed');
  }

  walkAst(statement, (node) => {
    const nodeType = getNodeType(node);
    if (nodeType && DISALLOWED_AST_NODE_TYPES.has(nodeType)) {
      throw new QueryGatewayError('invalid_sql', 'Only SELECT statements are allowed');
    }

    const functionName = readFunctionNameFromAstNode(node);
    if (functionName) {
      const schema = functionName.parts.length > 1 ? functionName.parts[0] : undefined;
      const name = functionName.parts[functionName.parts.length - 1];
      if (schema && BLOCKED_SCHEMAS.has(schema)) {
        throw new QueryGatewayError('invalid_sql', `Schema ${schema} is not allowed`);
      }
      if (FUNCTION_DENYLIST.has(name) || !ALLOWED_FUNCTIONS.has(name)) {
        throw new QueryGatewayError('invalid_sql', `SQL function ${name} is not allowed`);
      }
    }

    const relationName = readRelationNameFromAstNode(node);
    if (relationName) {
      assertAllowedRelation(relationName.parts, cteNames);
    }
  });
}

function tokenizeSql(sql: string): Token[] {
  const tokens: Token[] = [];
  let index = 0;

  while (index < sql.length) {
    const char = sql[index];
    const next = sql[index + 1];

    if (/\s/.test(char)) {
      index += 1;
      continue;
    }
    if (char === '-' && next === '-') {
      index += 2;
      while (index < sql.length && sql[index] !== '\n') {
        index += 1;
      }
      continue;
    }
    if (char === '/' && next === '*') {
      index += 2;
      while (index < sql.length && !(sql[index] === '*' && sql[index + 1] === '/')) {
        index += 1;
      }
      index += 2;
      continue;
    }
    if (char === "'") {
      const start = index;
      index += 1;
      while (index < sql.length) {
        if (sql[index] === "'" && sql[index + 1] === "'") {
          index += 2;
          continue;
        }
        if (sql[index] === "'") {
          index += 1;
          break;
        }
        index += 1;
      }
      tokens.push({ type: 'string', value: sql.slice(start, index) });
      continue;
    }
    if (char === '"') {
      index += 1;
      let value = '';
      while (index < sql.length) {
        if (sql[index] === '"' && sql[index + 1] === '"') {
          value += '"';
          index += 2;
          continue;
        }
        if (sql[index] === '"') {
          index += 1;
          break;
        }
        value += sql[index];
        index += 1;
      }
      tokens.push({ type: 'identifier', value });
      continue;
    }
    if (/[A-Za-z_]/.test(char)) {
      const start = index;
      index += 1;
      while (index < sql.length && /[A-Za-z0-9_$]/.test(sql[index])) {
        index += 1;
      }
      tokens.push({ type: 'identifier', value: sql.slice(start, index).toLowerCase() });
      continue;
    }
    if (/[0-9]/.test(char)) {
      const start = index;
      index += 1;
      while (index < sql.length && /[0-9.]/.test(sql[index])) {
        index += 1;
      }
      tokens.push({ type: 'number', value: sql.slice(start, index) });
      continue;
    }

    tokens.push({ type: 'symbol', value: char });
    index += 1;
  }

  return tokens;
}

function hasSemicolonOutsideString(sql: string): boolean {
  return tokenizeSql(sql).some((token) => token.type === 'symbol' && token.value === ';');
}

function collectCteNames(tokens: Token[]): Set<string> {
  const names = new Set<string>();
  if (tokens[0]?.type !== 'identifier' || tokens[0].value !== 'with') {
    return names;
  }

  let index = 1;
  if (tokens[index]?.type === 'identifier' && tokens[index].value === 'recursive') {
    index += 1;
  }

  while (index < tokens.length) {
    const candidate = tokens[index];
    if (candidate?.type !== 'identifier') {
      break;
    }
    names.add(candidate.value.toLowerCase());
    index += 1;

    while (index < tokens.length && !(tokens[index].type === 'identifier' && tokens[index].value === 'as')) {
      index += 1;
    }
    if (tokens[index]?.value !== 'as') {
      break;
    }
    index += 1;

    if (tokens[index]?.value === '(') {
      index = skipBalanced(tokens, index);
    }

    if (tokens[index]?.value === ',') {
      index += 1;
      continue;
    }
    break;
  }

  return names;
}

function assertAllowedRelation(parts: string[], cteNames = new Set<string>()): void {
  const schema = parts.length > 1 ? parts[0] : undefined;
  const table = parts[parts.length - 1];
  const normalized = parts.join('.');

  if (schema && BLOCKED_SCHEMAS.has(schema)) {
    throw new QueryGatewayError('invalid_sql', `Schema ${schema} is not allowed`);
  }
  if (schema && normalized !== `enterprise_ai.${table}`) {
    throw new QueryGatewayError('invalid_sql', `Relation ${normalized} is not allowlisted`);
  }
  if (schema && !ALLOWED_RELATIONS.has(normalized)) {
    throw new QueryGatewayError('invalid_sql', `Relation ${normalized} is not allowlisted`);
  }
  if (!schema && !ALLOWED_UNQUALIFIED_RELATIONS.has(table) && !cteNames.has(table)) {
    throw new QueryGatewayError('invalid_sql', `Relation ${table} is not allowlisted`);
  }
}

function getNodeType(node: unknown): string | undefined {
  if (!isRecord(node)) {
    return undefined;
  }
  const type = node.type ?? node.kind;
  return typeof type === 'string' ? type.toLowerCase() : undefined;
}

function readFunctionNameFromAstNode(node: unknown): { parts: string[] } | null {
  if (!isRecord(node)) {
    return null;
  }
  if (getNodeType(node) !== 'call') {
    return null;
  }

  const rawName = node.function ?? node.name;
  const parts = normalizeAstName(rawName);
  if (parts.length === 0 && isRecord(rawName)) {
    const nestedParts = normalizeAstName(rawName.name);
    return nestedParts.length > 0 ? { parts: nestedParts } : null;
  }
  return parts.length > 0 ? { parts } : null;
}

function readRelationNameFromAstNode(node: unknown): { parts: string[] } | null {
  if (!isRecord(node)) {
    return null;
  }

  const relationCandidate = node.table ?? node.name;
  const parts = normalizeAstName(relationCandidate);
  if (parts.length === 0) {
    return null;
  }

  const nodeType = getNodeType(node);
  if (nodeType === 'table') {
    const schemaValue = isRecord(relationCandidate) && relationCandidate.schema
      ? relationCandidate.schema
      : node.schema;
    const schemaParts = normalizeAstName(schemaValue);
    if (schemaParts.length > 0 && parts[0] !== schemaParts[schemaParts.length - 1]) {
      return { parts: [...schemaParts, ...parts] };
    }
    return { parts };
  }

  return null;
}

function normalizeAstName(value: unknown): string[] {
  if (typeof value === 'string') {
    return value.split('.').map((part) => part.toLowerCase()).filter(Boolean);
  }
  if (Array.isArray(value)) {
    return value.flatMap((part) => normalizeAstName(part));
  }
  if (isRecord(value)) {
    if (typeof value.schema === 'string' && typeof value.name === 'string') {
      return normalizeAstName(`${value.schema}.${value.name}`);
    }
    if (typeof value.name === 'string') {
      return normalizeAstName(value.name);
    }
    if (typeof value.text === 'string') {
      return normalizeAstName(value.text);
    }
  }
  return [];
}

function walkAst(node: unknown, visitor: (node: unknown) => void): void {
  if (!isRecord(node) && !Array.isArray(node)) {
    return;
  }

  visitor(node);
  if (Array.isArray(node)) {
    for (const item of node) {
      walkAst(item, visitor);
    }
    return;
  }

  for (const value of Object.values(node)) {
    if (isRecord(value) || Array.isArray(value)) {
      walkAst(value, visitor);
    }
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function skipBalanced(tokens: Token[], startIndex: number): number {
  let depth = 0;
  let index = startIndex;
  while (index < tokens.length) {
    if (tokens[index].value === '(') {
      depth += 1;
    } else if (tokens[index].value === ')') {
      depth -= 1;
      if (depth === 0) {
        return index + 1;
      }
    }
    index += 1;
  }
  return index;
}

function normalizeMaxRows(requested: number | undefined, configured: number): number {
  const configCap = normalizePositiveInteger(configured, 5000);
  if (requested === undefined) {
    return configCap;
  }
  return Math.min(normalizePositiveInteger(requested, configCap), configCap);
}

function normalizePositiveInteger(value: number, fallback: number): number {
  if (!Number.isFinite(value)) {
    return fallback;
  }
  return Math.max(1, Math.floor(value));
}

function resolveColumns(
  result: QueryResult<Record<string, unknown>>,
  rows: Record<string, unknown>[],
): string[] {
  if (result.fields?.length) {
    return result.fields.map((field) => field.name);
  }
  return Object.keys(rows[0] ?? {});
}

async function rollbackQuietly(client: PoolClientLike): Promise<void> {
  try {
    await client.query('ROLLBACK');
  } catch {
    // Ignore rollback errors after a failed transaction.
  }
}

function previewSql(sql: string): string {
  return sql.replace(/\s+/g, ' ').trim().slice(0, 500);
}
