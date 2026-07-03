# Enterprise AI File Workbench Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add first-release Enterprise AI file workbench support: upload files in the existing chat, generate `xlsx`/`csv` artifacts from queries or uploaded files, perform basic uploaded `.xlsx` template filling, and return 24-hour temporary download links.

**Architecture:** Keep the existing enterprise AI chat and readonly query path. Add a bounded file-workbench module with session-scoped `inputs/` and `outputs/`, internal agent-only file endpoints, artifact registration, hashed temporary download tokens, and frontend upload/artifact cards. Open-ended transformations may still use agent-written scripts, but those scripts can only read registered inputs and write registered outputs.

Security and integration invariants (review 2026-07-03):

1. Internal file endpoints NEVER accept a `work_dir` from the request body. The
   session token is available inside the agent process, so any body-supplied
   path is agent-controlled. `verifySessionToken` returns the session's
   `workDir` and all internal file operations resolve against it server-side.
2. Template/input paths passed by the agent are relative and validated for
   containment under `inputs/` before any read.
3. Download URLs are built from `config.publicBaseUrl` (default
   `/api/enterprise-ai`) — nginx only proxies `/api/enterprise-ai/` to this
   service, so a bare `/artifacts/download/...` link 404s at the web origin.
4. Artifact cards do not depend on agent text. After the runtime loop, the
   server lists `file` artifacts registered for the run, mints download
   tokens, streams one `artifact` event per file, and persists the payloads in
   the assistant message metadata so history rendering works.

**Tech Stack:** TypeScript/Node/Express/Vitest/Supertest in `finance-agents/enterprise_ai_assistant`, React/Vitest in `finance-web`, PostgreSQL migrations/tests in `finance-mcp`, `multer` for uploads, `exceljs` for XLSX inspect/export/basic template fill.

---

## File Structure

Create focused modules instead of growing `server.ts`, `internalServer.ts`, or `runtime/claudeAgentRuntime.ts` unnecessarily.

### Backend service files

- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/types.ts`
  - Shared file manifest, upload, output, and route classification types.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/pathPolicy.ts`
  - Workspace path validation for `inputs/`, `outputs/`, `results/`, `scripts/`, `tools/`, and context files.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/manifest.ts`
  - Read/write session file manifest under `work/tools/file_manifest.json`.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/fileInspector.ts`
  - Inspect CSV/XLSX headers, sheets, row counts, and small samples.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/uploadService.ts`
  - Store uploaded files in session `inputs/`, sanitize names, inspect files, update manifest.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/artifactService.ts`
  - Validate output files, copy them to artifact storage, record metadata, create download token payloads.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/exportTools.ts`
  - Fixed `csv`/`xlsx` export and basic `.xlsx` template fill helpers.
- Create `finance-agents/enterprise_ai_assistant/src/artifacts/downloadTokens.ts`
  - Generate, hash, verify, and expire temporary download tokens.
- Modify `finance-agents/enterprise_ai_assistant/src/artifacts/artifactRepository.ts`
  - Add artifact loading and download-token persistence methods.
- Modify `finance-agents/enterprise_ai_assistant/src/sessions/workspace.ts`
  - Add `inputsDir` and `outputsDir`.
- Modify `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`
  - Write `tools/file_manifest.json` and `tools/file_workbench.mjs`.
- Modify `finance-agents/enterprise_ai_assistant/src/runtime/claudeAgentRuntime.ts`
  - Pass `ENTERPRISE_AI_RUN_ID`, restrict tool permissions by subdirectory, allow file workbench commands.
- Modify `finance-agents/enterprise_ai_assistant/src/runtime/types.ts`
  - Add `runId` to runtime requests.
- Modify `finance-agents/enterprise_ai_assistant/src/server.ts`
  - Add authenticated upload endpoint and unauthenticated token download endpoint.
- Modify `finance-agents/enterprise_ai_assistant/src/internalServer.ts`
  - Add session-token-protected internal file workbench endpoints.
- Modify `finance-agents/enterprise_ai_assistant/src/config.ts`
  - Add artifact/upload configuration.
- Modify `finance-agents/enterprise_ai_assistant/package.json`
  - Add `multer`, `@types/multer`, and `exceljs`.

### Database and migration files

- Create `finance-mcp/auth/migrations/052_enterprise_ai_file_workbench.sql`
  - Add upload, artifact metadata, and download-token persistence.
- Modify `finance-mcp/auth/migrations/README.md`
  - Register migration `052`.
- Create `finance-mcp/tests/test_enterprise_ai_file_workbench_migration_sql.py`
  - Assert migration has token hashing columns, expiry indexes, and upload table.

### Frontend files

- Modify `finance-web/src/enterprise-ai/types.ts`
  - Add upload and artifact event payload types.
- Modify `finance-web/src/enterprise-ai/enterpriseAiApi.ts`
  - Add upload API and accept file ids when streaming chat.
- Modify `finance-web/src/App.tsx`
  - Track enterprise AI uploaded files for the current chat and pass file ids to stream.
- Modify `finance-web/src/components/ChatArea.tsx`
  - Allow enterprise AI file uploads in the composer.
- Modify `finance-web/src/components/MessageBubble.tsx`
  - Render artifact download cards.
- Create or modify frontend tests under `finance-web/src/enterprise-ai/__tests__/` and `finance-web/tests/components/`.

---

## Task 1: Persistence And Config Foundation

**Files:**
- Create: `finance-mcp/auth/migrations/052_enterprise_ai_file_workbench.sql`
- Modify: `finance-mcp/auth/migrations/README.md`
- Create: `finance-mcp/tests/test_enterprise_ai_file_workbench_migration_sql.py`
- Modify: `finance-agents/enterprise_ai_assistant/src/config.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/config.test.ts`

- [ ] **Step 1: Write failing migration test**

Create `finance-mcp/tests/test_enterprise_ai_file_workbench_migration_sql.py`:

```python
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "auth" / "migrations" / "052_enterprise_ai_file_workbench.sql"


def test_file_workbench_migration_creates_upload_and_token_tables() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_uploaded_file" in sql
    assert "CREATE TABLE IF NOT EXISTS public.enterprise_ai_artifact_download_token" in sql
    assert "token_hash text NOT NULL" in sql
    assert "expires_at timestamptz NOT NULL" in sql
    assert "revoked_at timestamptz" in sql
    assert "CREATE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_token_hash" in sql
    assert "CREATE INDEX IF NOT EXISTS idx_enterprise_ai_uploaded_file_session" in sql


def test_file_workbench_migration_extends_artifacts_with_download_metadata() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE public.enterprise_ai_artifact" in sql
    assert "ADD COLUMN IF NOT EXISTS original_filename" in sql
    assert "ADD COLUMN IF NOT EXISTS content_type" in sql
    assert "ADD COLUMN IF NOT EXISTS size_bytes" in sql
    assert "ADD COLUMN IF NOT EXISTS checksum" in sql
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
.venv/bin/python -m pytest finance-mcp/tests/test_enterprise_ai_file_workbench_migration_sql.py -q
```

Expected: `FAIL` because `052_enterprise_ai_file_workbench.sql` does not exist.

- [ ] **Step 3: Add migration**

Create `finance-mcp/auth/migrations/052_enterprise_ai_file_workbench.sql`:

```sql
-- Enterprise AI file workbench uploads, artifact metadata, and temporary download tokens.

ALTER TABLE public.enterprise_ai_artifact
    ADD COLUMN IF NOT EXISTS original_filename text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS content_type text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS size_bytes bigint DEFAULT 0 NOT NULL,
    ADD COLUMN IF NOT EXISTS checksum text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS expires_at timestamptz;

CREATE TABLE IF NOT EXISTS public.enterprise_ai_uploaded_file (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL,
    company_id uuid NOT NULL,
    owner_user_id uuid,
    original_filename text NOT NULL,
    safe_filename text NOT NULL,
    content_type text DEFAULT ''::text NOT NULL,
    size_bytes bigint DEFAULT 0 NOT NULL,
    checksum text DEFAULT ''::text NOT NULL,
    storage_ref text DEFAULT ''::text NOT NULL,
    role_hint text DEFAULT 'unknown'::text NOT NULL,
    manifest jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamptz DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT enterprise_ai_uploaded_file_role_check CHECK (
        role_hint = ANY (ARRAY['source', 'template', 'unknown'])
    )
);

-- 复合外键同时校验 session 归属公司，防止跨公司挂载（repo 版本即此形态）。
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_uploaded_file_company_id_fkey') THEN
        ALTER TABLE ONLY public.enterprise_ai_uploaded_file
            ADD CONSTRAINT enterprise_ai_uploaded_file_company_id_fkey
            FOREIGN KEY (company_id) REFERENCES public.company(id) ON DELETE CASCADE;
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'enterprise_ai_uploaded_file_session_company_fkey') THEN
        ALTER TABLE ONLY public.enterprise_ai_uploaded_file
            ADD CONSTRAINT enterprise_ai_uploaded_file_session_company_fkey
            FOREIGN KEY (session_id, company_id)
            REFERENCES public.enterprise_ai_session(id, company_id) ON DELETE CASCADE;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_uploaded_file_session
    ON public.enterprise_ai_uploaded_file (session_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_uploaded_file_company
    ON public.enterprise_ai_uploaded_file (company_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.enterprise_ai_artifact_download_token (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    artifact_id uuid NOT NULL REFERENCES public.enterprise_ai_artifact(id) ON DELETE CASCADE,
    token_hash text NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_token_hash
    ON public.enterprise_ai_artifact_download_token (token_hash);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_token_artifact
    ON public.enterprise_ai_artifact_download_token (artifact_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_enterprise_ai_artifact_token_expiry
    ON public.enterprise_ai_artifact_download_token (expires_at);
```

- [ ] **Step 4: Update migration README**

Modify `finance-mcp/auth/migrations/README.md` to include:

```markdown
52. **052_enterprise_ai_file_workbench.sql** - 企业 AI 文件工作台上传文件、产物元数据与临时下载 token
```

Also update the "当前最新增量迁移" line to:

```markdown
- 当前最新增量迁移：`052_enterprise_ai_file_workbench.sql`。
```

- [ ] **Step 5: Add failing config test**

Append to `finance-agents/enterprise_ai_assistant/tests/config.test.ts`:

```typescript
it('loads file workbench artifact and upload settings with safe defaults', () => {
  const config = loadConfig({
    JWT_SECRET: 'secret',
    ENTERPRISE_AI_RUNTIME: 'mock',
    ENTERPRISE_AI_API_KEY: 'test-key',
  });

  expect(config.artifactRoot).toBe('/var/lib/tally/enterprise-ai/artifacts');
  expect(config.downloadTokenTtlHours).toBe(24);
  expect(config.uploadMaxBytes).toBe(20 * 1024 * 1024);
  expect(config.generatedFileMaxBytes).toBe(50 * 1024 * 1024);
});
```

- [ ] **Step 6: Run config test to verify it fails**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/config.test.ts
```

Expected: `FAIL` because `artifactRoot`, `downloadTokenTtlHours`, `uploadMaxBytes`, and `generatedFileMaxBytes` do not exist on `AppConfig`.

- [ ] **Step 7: Implement config fields**

Modify `finance-agents/enterprise_ai_assistant/src/config.ts`:

```typescript
export interface AppConfig {
  // existing fields...
  artifactRoot: string;
  downloadTokenTtlHours: number;
  uploadMaxBytes: number;
  generatedFileMaxBytes: number;
}
```

Inside `loadConfig`, add:

```typescript
const workRoot = env.ENTERPRISE_AI_WORK_ROOT || '/var/lib/tally/enterprise-ai';

return {
  // existing fields...
  workRoot,
  artifactRoot: env.ENTERPRISE_AI_ARTIFACT_ROOT || `${workRoot}/artifacts`,
  downloadTokenTtlHours: parseInteger(env.ENTERPRISE_AI_DOWNLOAD_TOKEN_TTL_HOURS, 24),
  uploadMaxBytes: parseInteger(env.ENTERPRISE_AI_UPLOAD_MAX_BYTES, 20 * 1024 * 1024),
  generatedFileMaxBytes: parseInteger(
    env.ENTERPRISE_AI_GENERATED_FILE_MAX_BYTES,
    50 * 1024 * 1024,
  ),
};
```

Replace the existing direct `workRoot: env.ENTERPRISE_AI_WORK_ROOT || '/var/lib/tally/enterprise-ai'` assignment with `workRoot`.

- [ ] **Step 8: Verify task tests pass**

Run:

```bash
.venv/bin/python -m pytest finance-mcp/tests/test_enterprise_ai_file_workbench_migration_sql.py -q
cd finance-agents/enterprise_ai_assistant && npm test -- tests/config.test.ts
```

Expected: both commands pass.

- [ ] **Step 9: Commit**

```bash
git add finance-mcp/auth/migrations/052_enterprise_ai_file_workbench.sql \
  finance-mcp/auth/migrations/README.md \
  finance-mcp/tests/test_enterprise_ai_file_workbench_migration_sql.py \
  finance-agents/enterprise_ai_assistant/src/config.ts \
  finance-agents/enterprise_ai_assistant/tests/config.test.ts
git commit -m "feat: add enterprise ai file workbench persistence"
```

---

## Task 2: Workspace Manifest And Path Policy

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/sessions/workspace.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/types.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/pathPolicy.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/manifest.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/fileWorkbenchPathPolicy.test.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/fileWorkbenchManifest.test.ts`

- [ ] **Step 1: Write failing workspace test**

Append to `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts`:

```typescript
it('creates input and output directories for file workbench runs', async () => {
  const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-file-workbench-'));
  try {
    const workspace = buildWorkspacePaths({
      workRoot: root,
      companyId: 'company-1',
      sessionId: 'session-1',
    });

    await ensureWorkspace(workspace);

    expect(workspace.inputsDir).toBe(join(root, 'company-1', 'session-1', 'work', 'inputs'));
    expect(workspace.outputsDir).toBe(join(root, 'company-1', 'session-1', 'work', 'outputs'));
    await expect(readFile(join(workspace.inputsDir, '.keep'), 'utf-8')).resolves.toBe('');
    await expect(readFile(join(workspace.outputsDir, '.keep'), 'utf-8')).resolves.toBe('');
  } finally {
    await rm(root, { force: true, recursive: true });
  }
});
```

- [ ] **Step 2: Write failing path policy test**

Create `finance-agents/enterprise_ai_assistant/tests/fileWorkbenchPathPolicy.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import {
  canReadWorkspacePath,
  canWriteWorkspacePath,
  resolveOutputPath,
} from '../src/file-workbench/pathPolicy.js';

describe('file workbench path policy', () => {
  const workDir = '/tmp/tally-enterprise-ai/company/session/work';

  it('allows reads only from approved workspace areas', () => {
    expect(canReadWorkspacePath(workDir, `${workDir}/inputs/a.xlsx`)).toBe(true);
    expect(canReadWorkspacePath(workDir, `${workDir}/results/a.json`)).toBe(true);
    expect(canReadWorkspacePath(workDir, `${workDir}/scripts/merge.py`)).toBe(true);
    expect(canReadWorkspacePath(workDir, `${workDir}/outputs/report.xlsx`)).toBe(true);
    expect(canReadWorkspacePath(workDir, `${workDir}/context.md`)).toBe(true);
    expect(canReadWorkspacePath(workDir, `${workDir}/../home/.claude.json`)).toBe(false);
    expect(canReadWorkspacePath(workDir, '/Users/kevin/Desktop/private.xlsx')).toBe(false);
  });

  it('allows writes only to scripts results and outputs', () => {
    expect(canWriteWorkspacePath(workDir, `${workDir}/scripts/merge.py`)).toBe(true);
    expect(canWriteWorkspacePath(workDir, `${workDir}/results/summary.json`)).toBe(true);
    expect(canWriteWorkspacePath(workDir, `${workDir}/outputs/report.xlsx`)).toBe(true);
    expect(canWriteWorkspacePath(workDir, `${workDir}/inputs/source.xlsx`)).toBe(false);
    expect(canWriteWorkspacePath(workDir, `${workDir}/context.md`)).toBe(false);
  });

  it('resolves registered output paths under outputs only', () => {
    expect(resolveOutputPath(workDir, 'report.xlsx')).toBe(`${workDir}/outputs/report.xlsx`);
    expect(() => resolveOutputPath(workDir, '../secret.xlsx')).toThrow('invalid output path');
  });
});
```

- [ ] **Step 3: Write failing manifest test**

Create `finance-agents/enterprise_ai_assistant/tests/fileWorkbenchManifest.test.ts`:

```typescript
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import { describe, expect, it } from 'vitest';

import { appendUploadedFileManifest, readFileManifest } from '../src/file-workbench/manifest.js';

describe('file workbench manifest', () => {
  it('writes and reads uploaded file manifest entries', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-manifest-'));
    try {
      await appendUploadedFileManifest(workDir, {
        fileId: 'file-1',
        originalFilename: '账单.xlsx',
        safeFilename: 'file-1__账单.xlsx',
        relativePath: 'inputs/file-1__账单.xlsx',
        contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        sizeBytes: 1024,
        checksum: 'sha256:abc',
        roleHint: 'source',
        sheets: [{ name: 'Sheet1', rowCount: 2, columnCount: 2, headers: ['订单号'], sampleRows: [] }],
      });

      const manifest = await readFileManifest(workDir);
      expect(manifest.files).toHaveLength(1);
      expect(manifest.files[0]).toMatchObject({
        fileId: 'file-1',
        originalFilename: '账单.xlsx',
        roleHint: 'source',
      });

      const raw = await readFile(join(workDir, 'tools', 'file_manifest.json'), 'utf-8');
      expect(JSON.parse(raw).files[0].relativePath).toBe('inputs/file-1__账单.xlsx');
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });
});
```

- [ ] **Step 4: Run tests to verify they fail**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/workspace.test.ts tests/fileWorkbenchPathPolicy.test.ts tests/fileWorkbenchManifest.test.ts
```

Expected: `FAIL` because workspace fields and file-workbench modules do not exist.

- [ ] **Step 5: Implement workspace directories**

Modify `finance-agents/enterprise_ai_assistant/src/sessions/workspace.ts`:

```typescript
import { mkdir, writeFile } from 'node:fs/promises';
import { join, normalize } from 'node:path';

export interface SessionWorkspace {
  homeDir: string;
  workDir: string;
  scriptsDir: string;
  resultsDir: string;
  tracesDir: string;
  inputsDir: string;
  outputsDir: string;
}

export function buildWorkspacePaths(input: {
  workRoot: string;
  companyId: string;
  sessionId: string;
}): SessionWorkspace {
  const sessionRoot = normalize(join(input.workRoot, input.companyId, input.sessionId));
  const workDir = join(sessionRoot, 'work');
  return {
    homeDir: join(sessionRoot, 'home'),
    workDir,
    scriptsDir: join(workDir, 'scripts'),
    resultsDir: join(workDir, 'results'),
    tracesDir: join(workDir, 'traces'),
    inputsDir: join(workDir, 'inputs'),
    outputsDir: join(workDir, 'outputs'),
  };
}

export async function ensureWorkspace(workspace: SessionWorkspace): Promise<void> {
  await Promise.all([
    mkdir(workspace.homeDir, { recursive: true }),
    mkdir(workspace.workDir, { recursive: true }),
    mkdir(workspace.scriptsDir, { recursive: true }),
    mkdir(workspace.resultsDir, { recursive: true }),
    mkdir(workspace.tracesDir, { recursive: true }),
    mkdir(workspace.inputsDir, { recursive: true }),
    mkdir(workspace.outputsDir, { recursive: true }),
    mkdir(join(workspace.workDir, 'tools'), { recursive: true }),
  ]);
  await Promise.all([
    writeFile(join(workspace.inputsDir, '.keep'), '', { flag: 'a' }),
    writeFile(join(workspace.outputsDir, '.keep'), '', { flag: 'a' }),
  ]);
}
```

- [ ] **Step 6: Implement file workbench types**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/types.ts`:

```typescript
export type UploadedFileRoleHint = 'source' | 'template' | 'unknown';
export type GeneratedOutputKind =
  | 'query_export'
  | 'file_transform'
  | 'template_fill'
  | 'diff_output'
  | 'summary_output';

export interface FileSheetPreview {
  name: string;
  rowCount: number;
  columnCount: number;
  headers: string[];
  sampleRows: Record<string, unknown>[];
}

export interface UploadedFileManifestEntry {
  fileId: string;
  originalFilename: string;
  safeFilename: string;
  relativePath: string;
  contentType: string;
  sizeBytes: number;
  checksum: string;
  roleHint: UploadedFileRoleHint;
  sheets: FileSheetPreview[];
}

export interface FileManifest {
  version: 1;
  files: UploadedFileManifestEntry[];
}
```

- [ ] **Step 7: Implement path policy**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/pathPolicy.ts`:

```typescript
import path from 'node:path';

// scripts/outputs 可读：agent 需要读回自己写的脚本与产物做自检（Edit 前必须 Read）。
const READABLE_ROOTS = ['inputs', 'results', 'tools', 'scripts', 'outputs'];
const WRITABLE_ROOTS = ['scripts', 'results', 'outputs'];
const READABLE_FILES = new Set(['context.md', 'question.md', 'company_data_context.json']);

function resolveInWorkDir(workDir: string, targetPath: string): string {
  const root = path.resolve(workDir);
  const target = path.resolve(workDir, targetPath);
  if (target !== root && !target.startsWith(`${root}${path.sep}`)) {
    throw new Error('path is outside workspace');
  }
  return target;
}

function firstSegment(workDir: string, targetPath: string): string {
  const root = path.resolve(workDir);
  const target = resolveInWorkDir(workDir, targetPath);
  const relative = path.relative(root, target);
  return relative.split(path.sep)[0] || '';
}

export function canReadWorkspacePath(workDir: string, targetPath: string): boolean {
  try {
    const root = path.resolve(workDir);
    const target = resolveInWorkDir(workDir, targetPath);
    const relative = path.relative(root, target);
    if (READABLE_FILES.has(relative)) {
      return true;
    }
    return READABLE_ROOTS.includes(firstSegment(workDir, targetPath));
  } catch {
    return false;
  }
}

export function canWriteWorkspacePath(workDir: string, targetPath: string): boolean {
  try {
    return WRITABLE_ROOTS.includes(firstSegment(workDir, targetPath));
  } catch {
    return false;
  }
}

export function resolveOutputPath(workDir: string, filename: string): string {
  const clean = path.basename(String(filename || '').trim());
  if (!clean || clean !== filename || clean.includes('..')) {
    throw new Error('invalid output path');
  }
  return path.join(path.resolve(workDir), 'outputs', clean);
}
```

- [ ] **Step 8: Implement manifest read/write**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/manifest.ts`:

```typescript
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

import type { FileManifest, UploadedFileManifestEntry } from './types.js';

const EMPTY_MANIFEST: FileManifest = { version: 1, files: [] };

export function manifestPath(workDir: string): string {
  return join(workDir, 'tools', 'file_manifest.json');
}

export async function readFileManifest(workDir: string): Promise<FileManifest> {
  try {
    const raw = await readFile(manifestPath(workDir), 'utf-8');
    const parsed = JSON.parse(raw) as FileManifest;
    if (parsed.version !== 1 || !Array.isArray(parsed.files)) {
      return EMPTY_MANIFEST;
    }
    return parsed;
  } catch {
    return EMPTY_MANIFEST;
  }
}

export async function writeFileManifest(workDir: string, manifest: FileManifest): Promise<void> {
  await mkdir(join(workDir, 'tools'), { recursive: true });
  await writeFile(manifestPath(workDir), JSON.stringify(manifest, null, 2), 'utf-8');
}

export async function appendUploadedFileManifest(
  workDir: string,
  entry: UploadedFileManifestEntry,
): Promise<FileManifest> {
  const manifest = await readFileManifest(workDir);
  const next = {
    version: 1 as const,
    files: [...manifest.files.filter((file) => file.fileId !== entry.fileId), entry],
  };
  await writeFileManifest(workDir, next);
  return next;
}
```

- [ ] **Step 9: Verify tests pass**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/workspace.test.ts tests/fileWorkbenchPathPolicy.test.ts tests/fileWorkbenchManifest.test.ts
```

Expected: all tests pass.

- [ ] **Step 10: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/sessions/workspace.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/types.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/pathPolicy.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/manifest.ts \
  finance-agents/enterprise_ai_assistant/tests/workspace.test.ts \
  finance-agents/enterprise_ai_assistant/tests/fileWorkbenchPathPolicy.test.ts \
  finance-agents/enterprise_ai_assistant/tests/fileWorkbenchManifest.test.ts
git commit -m "feat: add enterprise ai file workbench workspace"
```

---

## Task 3: Artifact Registration And Temporary Download Links

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/artifacts/downloadTokens.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/artifacts/artifactRepository.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/artifactService.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/server.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/config.ts` (add `publicBaseUrl`)
- Modify: `finance-agents/enterprise_ai_assistant/tests/config.test.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/artifactDownloadTokens.test.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/artifactService.test.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/health.test.ts`

Add to `AppConfig` and `loadConfig` (nginx only proxies `/api/enterprise-ai/`
to this service, so generated download links must carry that prefix):

```typescript
publicBaseUrl: (env.ENTERPRISE_AI_PUBLIC_BASE_URL || '/api/enterprise-ai').replace(/\/$/, ''),
```

- [ ] **Step 1: Write failing token tests**

Create `finance-agents/enterprise_ai_assistant/tests/artifactDownloadTokens.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import {
  createDownloadToken,
  hashDownloadToken,
  isDownloadTokenActive,
} from '../src/artifacts/downloadTokens.js';

describe('artifact download tokens', () => {
  it('creates unguessable tokens and hashes them for storage', () => {
    const token = createDownloadToken();

    expect(token).toMatch(/^[A-Za-z0-9_-]{43,}$/);
    expect(hashDownloadToken(token)).toMatch(/^sha256:/);
    expect(hashDownloadToken(token)).toBe(hashDownloadToken(token));
  });

  it('treats expired and revoked token records as inactive', () => {
    const future = new Date(Date.now() + 60_000).toISOString();
    const past = new Date(Date.now() - 60_000).toISOString();

    expect(isDownloadTokenActive({ expiresAt: future, revokedAt: null })).toBe(true);
    expect(isDownloadTokenActive({ expiresAt: past, revokedAt: null })).toBe(false);
    expect(isDownloadTokenActive({ expiresAt: future, revokedAt: new Date().toISOString() })).toBe(false);
  });
});
```

- [ ] **Step 2: Write failing artifact service test**

Create `finance-agents/enterprise_ai_assistant/tests/artifactService.test.ts`:

```typescript
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import { describe, expect, it } from 'vitest';

import { LocalArtifactFileStore, registerGeneratedArtifact } from '../src/file-workbench/artifactService.js';

class FakeArtifactRepository {
  public recorded: Record<string, unknown>[] = [];
  async recordArtifact(input: Record<string, unknown>) {
    this.recorded.push(input);
    return 'artifact-1';
  }
  async createDownloadToken(input: Record<string, unknown>) {
    this.recorded.push(input);
    return 'token-row-1';
  }
}

describe('file workbench artifact service', () => {
  it('copies an output file, records artifact metadata, and returns a download URL', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-artifacts-'));
    const workDir = join(root, 'work');
    const outputsDir = join(workDir, 'outputs');
    await mkdir(outputsDir, { recursive: true });
    await writeFile(join(outputsDir, 'report.csv'), 'a,b\\n1,2\\n', 'utf-8');

    try {
      const repository = new FakeArtifactRepository();
      const result = await registerGeneratedArtifact({
        workDir,
        artifactRoot: join(root, 'artifact-store'),
        repository: repository as never,
        sessionId: 'session-1',
        runId: 'run-1',
        relativeOutputPath: 'report.csv',
        outputKind: 'query_export',
        downloadTokenTtlHours: 24,
        publicBaseUrl: '/api/enterprise-ai',
      });

      expect(result.artifactId).toBe('artifact-1');
      expect(result.downloadUrl).toMatch(/^\\/api\\/enterprise-ai\\/artifacts\\/download\\//);
      expect(result.expiresAt).toBeTruthy();
      expect(repository.recorded[0]).toMatchObject({
        sessionId: 'session-1',
        runId: 'run-1',
        artifactType: 'file',
        originalFilename: 'report.csv',
        contentType: 'text/csv',
        sizeBytes: 8,
      });
      await expect(readFile(result.storedPath, 'utf-8')).resolves.toBe('a,b\\n1,2\\n');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
```

- [ ] **Step 3: Run tests to verify they fail**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/artifactDownloadTokens.test.ts tests/artifactService.test.ts
```

Expected: `FAIL` because token and artifact service modules do not exist.

- [ ] **Step 4: Implement token helpers**

Create `finance-agents/enterprise_ai_assistant/src/artifacts/downloadTokens.ts`:

```typescript
import { createHash, randomBytes } from 'node:crypto';

export interface DownloadTokenRecordState {
  expiresAt: string;
  revokedAt?: string | null;
}

export function createDownloadToken(): string {
  return randomBytes(32).toString('base64url');
}

export function hashDownloadToken(token: string): string {
  return `sha256:${createHash('sha256').update(token).digest('hex')}`;
}

export function expiresAtFromNow(hours: number): string {
  return new Date(Date.now() + hours * 60 * 60 * 1000).toISOString();
}

export function isDownloadTokenActive(record: DownloadTokenRecordState): boolean {
  if (record.revokedAt) {
    return false;
  }
  return new Date(record.expiresAt).getTime() > Date.now();
}
```

- [ ] **Step 5: Extend artifact repository interface**

Modify `finance-agents/enterprise_ai_assistant/src/artifacts/artifactRepository.ts`:

```typescript
export interface StoredArtifactForDownload {
  id: string;
  storageRef: string;
  originalFilename: string;
  contentType: string;
  sizeBytes: number;
  checksum: string;
  tokenExpiresAt: string;
  tokenRevokedAt: string | null;
}

export interface ArtifactRepository {
  recordArtifact(input: {
    sessionId: string;
    runId: string;
    artifactType: EnterpriseAiArtifactType;
    storageRef: string;
    contentPreview: string;
    originalFilename?: string;
    contentType?: string;
    sizeBytes?: number;
    checksum?: string;
    expiresAt?: string;
    metadata?: Record<string, unknown>;
  }): Promise<string>;
  createDownloadToken(input: {
    artifactId: string;
    tokenHash: string;
    expiresAt: string;
  }): Promise<string>;
  getArtifactByDownloadTokenHash(tokenHash: string): Promise<StoredArtifactForDownload | null>;
}
```

Update `PostgresArtifactRepository.recordArtifact` insert to include the new artifact metadata columns. Add:

```typescript
async createDownloadToken(input: {
  artifactId: string;
  tokenHash: string;
  expiresAt: string;
}): Promise<string> {
  const client = await this.pool.connect();
  try {
    const result = await client.query<{ id: string }>(
      `
      INSERT INTO public.enterprise_ai_artifact_download_token (
        artifact_id,
        token_hash,
        expires_at
      )
      VALUES ($1, $2, $3)
      RETURNING id
      `,
      [input.artifactId, input.tokenHash, input.expiresAt],
    );
    const row = result.rows[0];
    if (!row) {
      throw new Error('Failed to create enterprise AI artifact download token');
    }
    return row.id;
  } finally {
    client.release();
  }
}
```

Add `getArtifactByDownloadTokenHash` with a join on `enterprise_ai_artifact_download_token` and `enterprise_ai_artifact`.

- [ ] **Step 6: Implement local artifact service**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/artifactService.ts`:

```typescript
import { createHash } from 'node:crypto';
import { copyFile, mkdir, readFile, stat } from 'node:fs/promises';
import path from 'node:path';

import type { ArtifactRepository } from '../artifacts/artifactRepository.js';
import { createDownloadToken, expiresAtFromNow, hashDownloadToken } from '../artifacts/downloadTokens.js';
import { resolveOutputPath } from './pathPolicy.js';
import type { GeneratedOutputKind } from './types.js';

export class LocalArtifactFileStore {
  constructor(private readonly root: string) {}

  async putFile(sourcePath: string, input: { runId: string; filename: string }): Promise<string> {
    const target = path.join(this.root, input.runId, input.filename);
    await mkdir(path.dirname(target), { recursive: true });
    await copyFile(sourcePath, target);
    return target;
  }
}

function contentTypeFor(filename: string): string {
  if (filename.endsWith('.csv')) return 'text/csv';
  if (filename.endsWith('.xlsx')) {
    return 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
  }
  return 'application/octet-stream';
}

async function checksumFor(pathname: string): Promise<string> {
  const data = await readFile(pathname);
  return `sha256:${createHash('sha256').update(data).digest('hex')}`;
}

export async function registerGeneratedArtifact(input: {
  workDir: string;
  artifactRoot: string;
  repository: ArtifactRepository;
  sessionId: string;
  runId: string;
  relativeOutputPath: string;
  outputKind: GeneratedOutputKind;
  downloadTokenTtlHours: number;
  publicBaseUrl: string;
}): Promise<{
  artifactId: string;
  filename: string;
  contentType: string;
  sizeBytes: number;
  checksum: string;
  downloadUrl: string;
  expiresAt: string;
  storedPath: string;
}> {
  const outputPath = resolveOutputPath(input.workDir, input.relativeOutputPath);
  const fileStat = await stat(outputPath);
  if (!fileStat.isFile()) {
    throw new Error('output path is not a file');
  }
  const filename = path.basename(outputPath);
  const store = new LocalArtifactFileStore(input.artifactRoot);
  const storedPath = await store.putFile(outputPath, { runId: input.runId, filename });
  const checksum = await checksumFor(outputPath);
  const contentType = contentTypeFor(filename);
  const expiresAt = expiresAtFromNow(input.downloadTokenTtlHours);
  const artifactId = await input.repository.recordArtifact({
    sessionId: input.sessionId,
    runId: input.runId,
    artifactType: 'file',
    storageRef: storedPath,
    contentPreview: filename,
    originalFilename: filename,
    contentType,
    sizeBytes: fileStat.size,
    checksum,
    expiresAt,
    metadata: { output_kind: input.outputKind },
  });
  const token = createDownloadToken();
  await input.repository.createDownloadToken({
    artifactId,
    tokenHash: hashDownloadToken(token),
    expiresAt,
  });
  return {
    artifactId,
    filename,
    contentType,
    sizeBytes: fileStat.size,
    checksum,
    downloadUrl: `${input.publicBaseUrl}/artifacts/download/${token}`,
    expiresAt,
    storedPath,
  };
}
```

- [ ] **Step 7: Add download endpoint test**

Append to `finance-agents/enterprise_ai_assistant/tests/health.test.ts`:

```typescript
it('downloads artifacts by temporary token without auth', async () => {
  const artifactRepository = {
    async getArtifactByDownloadTokenHash() {
      return {
        id: 'artifact-1',
        storageRef: '/tmp/enterprise-ai-download-test.csv',
        originalFilename: 'report.csv',
        contentType: 'text/csv',
        sizeBytes: 8,
        checksum: 'sha256:test',
        tokenExpiresAt: new Date(Date.now() + 60_000).toISOString(),
        tokenRevokedAt: null,
      };
    },
  };
  await import('node:fs/promises').then(({ writeFile }) =>
    writeFile('/tmp/enterprise-ai-download-test.csv', 'a,b\\n1,2\\n', 'utf-8'),
  );
  const app = createServer({
    config: { jwtSecret: 'secret' },
    runtime: createMockRuntime(),
    artifactRepository: artifactRepository as never,
  });

  const response = await request(app).get('/artifacts/download/test-token');

  expect(response.status).toBe(200);
  expect(response.header['content-disposition']).toContain('report.csv');
  expect(response.text).toBe('a,b\\n1,2\\n');
});
```

This test requires adding optional `artifactRepository` to `BrowserServerDeps`.

- [ ] **Step 8: Implement browser download endpoint**

Modify `finance-agents/enterprise_ai_assistant/src/server.ts` imports:

```typescript
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { basename } from 'node:path';
import type { ArtifactRepository } from './artifacts/artifactRepository.js';
import { hashDownloadToken, isDownloadTokenActive } from './artifacts/downloadTokens.js';
```

Extend `BrowserServerDeps`:

```typescript
artifactRepository?: ArtifactRepository;
```

Add route before auth-protected routes:

```typescript
app.get('/artifacts/download/:token', async (req, res) => {
  if (!deps.artifactRepository) {
    res.status(404).send('Not found');
    return;
  }
  const tokenHash = hashDownloadToken(req.params.token);
  const artifact = await deps.artifactRepository.getArtifactByDownloadTokenHash(tokenHash);
  if (!artifact || !isDownloadTokenActive({
    expiresAt: artifact.tokenExpiresAt,
    revokedAt: artifact.tokenRevokedAt,
  })) {
    res.status(410).send('Download link expired');
    return;
  }
  const fileStat = await stat(artifact.storageRef);
  if (!fileStat.isFile()) {
    res.status(404).send('Not found');
    return;
  }
  res.setHeader('Content-Type', artifact.contentType || 'application/octet-stream');
  res.setHeader(
    'Content-Disposition',
    `attachment; filename="${encodeURIComponent(artifact.originalFilename || basename(artifact.storageRef))}"`,
  );
  res.setHeader('Content-Length', String(fileStat.size));
  createReadStream(artifact.storageRef).pipe(res);
});
```

- [ ] **Step 9: Verify tests pass**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/artifactDownloadTokens.test.ts tests/artifactService.test.ts tests/health.test.ts
```

Expected: all tests pass.

- [ ] **Step 10: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/artifacts/downloadTokens.ts \
  finance-agents/enterprise_ai_assistant/src/artifacts/artifactRepository.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/artifactService.ts \
  finance-agents/enterprise_ai_assistant/src/server.ts \
  finance-agents/enterprise_ai_assistant/tests/artifactDownloadTokens.test.ts \
  finance-agents/enterprise_ai_assistant/tests/artifactService.test.ts \
  finance-agents/enterprise_ai_assistant/tests/health.test.ts
git commit -m "feat: add enterprise ai artifact downloads"
```

---

## Task 4: Upload Endpoint And File Inspection

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/package.json`
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/fileInspector.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/uploadService.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/server.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/fileInspector.test.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/uploadEndpoint.test.ts`

- [ ] **Step 1: Add dependencies**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm install multer exceljs
npm install -D @types/multer
```

Expected: `package.json` and `package-lock.json` update with `multer`, `exceljs`, and `@types/multer`.

- [ ] **Step 2: Write failing file inspector test**

Create `finance-agents/enterprise_ai_assistant/tests/fileInspector.test.ts`:

```typescript
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import { describe, expect, it } from 'vitest';

import { inspectUploadedFile } from '../src/file-workbench/fileInspector.js';

describe('file inspector', () => {
  it('inspects csv headers and samples', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-inspect-'));
    try {
      const file = join(root, 'orders.csv');
      await writeFile(file, '订单号,金额\\nA1,10\\nA2,20\\n', 'utf-8');

      const result = await inspectUploadedFile({
        path: file,
        originalFilename: 'orders.csv',
        contentType: 'text/csv',
      });

      expect(result.sheets[0]).toMatchObject({
        name: 'orders.csv',
        rowCount: 3,
        columnCount: 2,
        headers: ['订单号', '金额'],
      });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('inspects xlsx sheets and headers', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-inspect-xlsx-'));
    try {
      const file = join(root, 'template.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('明细');
      sheet.addRow(['订单号', '金额']);
      sheet.addRow(['A1', 10]);
      await workbook.xlsx.writeFile(file);

      const result = await inspectUploadedFile({
        path: file,
        originalFilename: 'template.xlsx',
        contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      });

      expect(result.sheets[0]).toMatchObject({
        name: '明细',
        rowCount: 2,
        columnCount: 2,
        headers: ['订单号', '金额'],
      });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
```

- [ ] **Step 3: Write failing upload endpoint test**

Create `finance-agents/enterprise_ai_assistant/tests/uploadEndpoint.test.ts`:

```typescript
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import jwt from 'jsonwebtoken';
import request from 'supertest';
import { describe, expect, it } from 'vitest';

import { createServer } from '../src/server.js';
import { createMockRuntime } from '../src/runtime/mockRuntime.js';
import { InMemoryRuntimeSessionStore } from '../src/runtime/sessionStore.js';

describe('enterprise AI upload endpoint', () => {
  it('uploads a csv into the current chat session and returns manifest preview', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-upload-'));
    const uploadFile = join(root, 'orders.csv');
    await writeFile(uploadFile, '订单号,金额\\nA1,10\\n', 'utf-8');
    try {
      const app = createServer({
        config: {
          jwtSecret: 'secret',
          model: 'deepseek-v4-pro',
          workRoot: root,
          uploadMaxBytes: 20 * 1024 * 1024,
        },
        runtime: createMockRuntime(),
        sessionStore: new InMemoryRuntimeSessionStore(),
      });
      const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

      const response = await request(app)
        .post('/uploads')
        .set('authorization', `Bearer ${token}`)
        .field('chatSessionId', 'chat-1')
        .attach('file', uploadFile);

      expect(response.status).toBe(200);
      expect(response.body.file).toMatchObject({
        originalFilename: 'orders.csv',
        roleHint: 'source',
      });
      expect(response.body.file.sheets[0].headers).toEqual(['订单号', '金额']);
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
```

- [ ] **Step 4: Run tests to verify they fail**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/fileInspector.test.ts tests/uploadEndpoint.test.ts
```

Expected: `FAIL` because inspector, upload service, and route are not implemented.

- [ ] **Step 5: Implement file inspector**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/fileInspector.ts` with CSV and XLSX parsing using `exceljs`:

```typescript
import { readFile } from 'node:fs/promises';
import path from 'node:path';

import ExcelJS from 'exceljs';

import type { FileSheetPreview, UploadedFileRoleHint } from './types.js';

export interface InspectUploadedFileInput {
  path: string;
  originalFilename: string;
  contentType: string;
}

export function inferRoleHint(filename: string): UploadedFileRoleHint {
  const lower = filename.toLowerCase();
  if (lower.includes('template') || filename.includes('模板')) return 'template';
  return 'source';
}

export async function inspectUploadedFile(
  input: InspectUploadedFileInput,
): Promise<{ sheets: FileSheetPreview[]; roleHint: UploadedFileRoleHint }> {
  if (input.originalFilename.toLowerCase().endsWith('.xlsx')) {
    return {
      roleHint: inferRoleHint(input.originalFilename),
      sheets: await inspectXlsx(input.path),
    };
  }
  return {
    roleHint: inferRoleHint(input.originalFilename),
    sheets: [await inspectCsv(input.path, input.originalFilename)],
  };
}

async function inspectCsv(filePath: string, filename: string): Promise<FileSheetPreview> {
  const raw = await readFile(filePath, 'utf-8');
  const lines = raw.split(/\r?\n/).filter(Boolean);
  const headers = splitCsvLine(lines[0] || '');
  return {
    name: path.basename(filename),
    rowCount: lines.length,
    columnCount: headers.length,
    headers,
    sampleRows: lines.slice(1, 6).map((line) => rowFromValues(headers, splitCsvLine(line))),
  };
}

async function inspectXlsx(filePath: string): Promise<FileSheetPreview[]> {
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.readFile(filePath);
  return workbook.worksheets.map((sheet) => {
    const headerRow = sheet.getRow(1);
    const headers = headerRow.values
      .slice(1)
      .map((value) => String(value ?? '').trim())
      .filter(Boolean);
    return {
      name: sheet.name,
      rowCount: sheet.rowCount,
      columnCount: sheet.columnCount,
      headers,
      sampleRows: [],
    };
  });
}

function splitCsvLine(line: string): string[] {
  return line.split(',').map((value) => value.trim());
}

function rowFromValues(headers: string[], values: string[]): Record<string, unknown> {
  return Object.fromEntries(headers.map((header, index) => [header, values[index] ?? '']));
}
```

- [ ] **Step 6: Implement upload service**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/uploadService.ts`:

```typescript
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, readFile, rename } from 'node:fs/promises';
import path from 'node:path';

import { appendUploadedFileManifest } from './manifest.js';
import { inspectUploadedFile } from './fileInspector.js';
import type { UploadedFileManifestEntry } from './types.js';

export async function storeUploadedFile(input: {
  workDir: string;
  tempPath: string;
  originalFilename: string;
  contentType: string;
  sizeBytes: number;
}): Promise<UploadedFileManifestEntry> {
  const fileId = randomUUID();
  const safeFilename = `${fileId}__${sanitizeFilename(input.originalFilename)}`;
  const inputsDir = path.join(input.workDir, 'inputs');
  await mkdir(inputsDir, { recursive: true });
  const target = path.join(inputsDir, safeFilename);
  await rename(input.tempPath, target);
  const checksum = await checksumFor(target);
  const inspected = await inspectUploadedFile({
    path: target,
    originalFilename: input.originalFilename,
    contentType: input.contentType,
  });
  const entry: UploadedFileManifestEntry = {
    fileId,
    originalFilename: input.originalFilename,
    safeFilename,
    relativePath: `inputs/${safeFilename}`,
    contentType: input.contentType,
    sizeBytes: input.sizeBytes,
    checksum,
    roleHint: inspected.roleHint,
    sheets: inspected.sheets,
  };
  await appendUploadedFileManifest(input.workDir, entry);
  return entry;
}

function sanitizeFilename(filename: string): string {
  const clean = path.basename(filename).replace(/[^\p{L}\p{N}._-]+/gu, '_');
  return clean || 'upload.bin';
}

async function checksumFor(filePath: string): Promise<string> {
  const data = await readFile(filePath);
  return `sha256:${createHash('sha256').update(data).digest('hex')}`;
}
```

- [ ] **Step 7: Implement upload endpoint**

Modify `finance-agents/enterprise_ai_assistant/src/server.ts`:

```typescript
import multer from 'multer';
import { storeUploadedFile } from './file-workbench/uploadService.js';
```

Add schema:

```typescript
const uploadFieldsSchema = z.object({
  chatSessionId: z.string().trim().min(1).max(128),
});
```

Inside `createServer`, after `sessionStore`:

```typescript
const upload = multer({
  dest: deps.config.workRoot || '/tmp/tally-enterprise-ai-uploads',
  limits: { fileSize: deps.config.uploadMaxBytes || 20 * 1024 * 1024 },
});
```

Add route:

```typescript
app.post('/uploads', requireAuth(deps.config.jwtSecret), upload.single('file'), async (req, res) => {
  const user = req.user;
  if (!user || !req.file) {
    res.status(400).json({ success: false, error: '请选择要上传的文件' });
    return;
  }
  const parsed = uploadFieldsSchema.safeParse(req.body);
  if (!parsed.success) {
    res.status(400).json({ success: false, error: '请选择企业 AI 对话' });
    return;
  }
  const model = deps.config.model || 'deepseek-v4-pro';
  const workRoot = deps.config.workRoot || '/tmp/tally-enterprise-ai';
  const session = await sessionStore.getOrCreateSession({
    companyId: user.companyId,
    userId: user.userId,
    chatSessionId: parsed.data.chatSessionId,
    model,
    workRoot,
  });
  const file = await storeUploadedFile({
    workDir: session.workDir,
    tempPath: req.file.path,
    originalFilename: req.file.originalname,
    contentType: req.file.mimetype,
    sizeBytes: req.file.size,
  });
  res.json({ success: true, file });
});
```

- [ ] **Step 8: Verify tests pass**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/fileInspector.test.ts tests/uploadEndpoint.test.ts
```

Expected: all tests pass.

- [ ] **Step 9: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/package.json \
  finance-agents/enterprise_ai_assistant/package-lock.json \
  finance-agents/enterprise_ai_assistant/src/file-workbench/fileInspector.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/uploadService.ts \
  finance-agents/enterprise_ai_assistant/src/server.ts \
  finance-agents/enterprise_ai_assistant/tests/fileInspector.test.ts \
  finance-agents/enterprise_ai_assistant/tests/uploadEndpoint.test.ts
git commit -m "feat: add enterprise ai file uploads"
```

---

## Task 5: Internal File Workbench Tools

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/exportTools.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts` (verifySessionToken returns `workDir`)
- Modify: `finance-agents/enterprise_ai_assistant/src/db/sessionRepository.ts` (internal token query selects `work_dir`)
- Modify: `finance-agents/enterprise_ai_assistant/src/internalServer.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/fileWorkbenchExportTools.test.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts`

Security invariant: `work_dir` NEVER comes from the request body. The session
token lives in the agent process environment, so any body-supplied path is
agent-controlled — a prompt-injected agent could write to
`<arbitrary>/outputs/` or read arbitrary templates. `verifySessionToken`
returns the session's `workDir` (both stores already hold it: in-memory record
field, `enterprise_ai_session.work_dir` column) and every internal file
endpoint resolves paths against that server-side value. Template paths from the
agent are relative and must resolve under `inputs/`.

- [ ] **Step 1: Write failing export tool tests**

Create `finance-agents/enterprise_ai_assistant/tests/fileWorkbenchExportTools.test.ts`:

```typescript
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import { describe, expect, it } from 'vitest';

import {
  exportRowsToCsv,
  exportRowsToXlsx,
  fillXlsxTemplateBasic,
} from '../src/file-workbench/exportTools.js';

describe('file workbench export tools', () => {
  it('exports rows to csv with a description block', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-export-'));
    try {
      await mkdir(join(root, 'outputs'));
      const output = await exportRowsToCsv({
        workDir: root,
        filename: 'summary.csv',
        description: '统计口径：按订单日期',
        rows: [{ 店铺: 'A', 金额: 100 }],
      });
      expect(output.relativePath).toBe('summary.csv');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('exports rows to xlsx with summary and data sheets', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-export-xlsx-'));
    try {
      await mkdir(join(root, 'outputs'));
      const output = await exportRowsToXlsx({
        workDir: root,
        filename: 'summary.xlsx',
        description: '统计口径：按订单日期',
        rows: [{ 店铺: 'A', 金额: 100 }],
      });
      const workbook = new ExcelJS.Workbook();
      await workbook.xlsx.readFile(join(root, 'outputs', output.relativePath));
      expect(workbook.getWorksheet('摘要')?.getCell('A1').value).toBe('说明');
      expect(workbook.getWorksheet('明细')?.getCell('A1').value).toBe('店铺');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('fills an uploaded xlsx template by placeholder values', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-fill-xlsx-'));
    try {
      await mkdir(join(root, 'inputs'), { recursive: true });
      await mkdir(join(root, 'outputs'), { recursive: true });
      const template = join(root, 'inputs', 'template.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.getCell('A1').value = '{{month}}';
      await workbook.xlsx.writeFile(template);

      const output = await fillXlsxTemplateBasic({
        workDir: root,
        templateRelativePath: 'inputs/template.xlsx',
        filename: 'filled.xlsx',
        placeholders: { month: '2026-06' },
        description: '基础填充',
      });

      const filled = new ExcelJS.Workbook();
      await filled.xlsx.readFile(join(root, 'outputs', output.relativePath));
      expect(filled.getWorksheet('账单')?.getCell('A1').value).toBe('2026-06');
      expect(filled.getWorksheet('摘要')?.getCell('A1').value).toBe('说明');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
```

- [ ] **Step 2: Run tests to verify failure**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/fileWorkbenchExportTools.test.ts
```

Expected: `FAIL` because `exportTools.ts` does not exist.

- [ ] **Step 3: Implement export tools**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/exportTools.ts`:

```typescript
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';

import ExcelJS from 'exceljs';

import { resolveOutputPath } from './pathPolicy.js';

export interface ExportRowsInput {
  workDir: string;
  filename: string;
  description: string;
  rows: Array<Record<string, unknown>>;
}

export async function exportRowsToCsv(input: ExportRowsInput): Promise<{ relativePath: string }> {
  const outputPath = resolveOutputPath(input.workDir, input.filename);
  await mkdir(path.dirname(outputPath), { recursive: true });
  const headers = Object.keys(input.rows[0] || {});
  const lines = [
    ['说明', escapeCsv(input.description)].join(','),
    '',
    headers.map(escapeCsv).join(','),
    ...input.rows.map((row) => headers.map((header) => escapeCsv(row[header])).join(',')),
  ];
  await writeFile(outputPath, `${lines.join('\n')}\n`, 'utf-8');
  return { relativePath: path.basename(outputPath) };
}

export async function exportRowsToXlsx(input: ExportRowsInput): Promise<{ relativePath: string }> {
  const outputPath = resolveOutputPath(input.workDir, input.filename);
  await mkdir(path.dirname(outputPath), { recursive: true });
  const workbook = new ExcelJS.Workbook();
  const summary = workbook.addWorksheet('摘要');
  summary.addRow(['说明']);
  summary.addRow([input.description]);
  const detail = workbook.addWorksheet('明细');
  const headers = Object.keys(input.rows[0] || {});
  detail.addRow(headers);
  input.rows.forEach((row) => detail.addRow(headers.map((header) => row[header] ?? '')));
  await workbook.xlsx.writeFile(outputPath);
  return { relativePath: path.basename(outputPath) };
}

export async function fillXlsxTemplateBasic(input: {
  workDir: string;
  templateRelativePath: string;
  filename: string;
  placeholders: Record<string, string | number>;
  description: string;
}): Promise<{ relativePath: string }> {
  const templatePath = path.resolve(input.workDir, input.templateRelativePath);
  const outputPath = resolveOutputPath(input.workDir, input.filename);
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.readFile(templatePath);
  workbook.eachSheet((sheet) => {
    sheet.eachRow((row) => {
      row.eachCell((cell) => {
        if (typeof cell.value === 'string') {
          cell.value = cell.value.replace(/\{\{([^{}]+)\}\}/g, (_match, key) =>
            String(input.placeholders[key] ?? ''),
          );
        }
      });
    });
  });
  const summary = workbook.getWorksheet('摘要') || workbook.addWorksheet('摘要');
  summary.getCell('A1').value = '说明';
  summary.getCell('A2').value = input.description;
  await workbook.xlsx.writeFile(outputPath);
  return { relativePath: path.basename(outputPath) };
}

function escapeCsv(value: unknown): string {
  const text = String(value ?? '');
  if (/[",\n\r]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}
```

- [ ] **Step 4: Extend verifySessionToken to return workDir**

In `finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts`, change
both implementations (and the `RuntimeSessionStore` interface) to:

```typescript
verifySessionToken(
  sessionId: string,
  token: string,
): Promise<{ id: string; companyId: string; workDir: string } | null>;
```

In-memory store: return `workDir: session.workDir`. Postgres store: extend
`InternalSessionRecord` in `src/db/sessionRepository.ts` with `workDir` and add
`work_dir` to the `getSessionForInternalToken` SELECT.

Update `internalServer.ts` deps type `verifySessionToken` return to include
`workDir`.

- [ ] **Step 5: Add internal endpoint tests**

Create `finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts` with supertest against `createInternalServer`. Cover:

1. 401 for an invalid session token on every file endpoint.
2. `POST /internal/files/export-rows` with a valid token writes into the
   workDir returned by `verifySessionToken` (NOT any body value — send a
   malicious `work_dir` in the body and assert it is ignored) and returns
   `success: true` with the relative output path.
3. `POST /internal/files/inspect` returns the manifest for the session workDir.
4. `POST /internal/files/fill-xlsx-template-basic` fills a template under
   `inputs/` and rejects `template_relative_path` values that escape `inputs/`
   (`../`, absolute paths) with 400.
5. `POST /internal/artifacts/register` copies an `outputs/` file into the
   artifact store, records metadata + hashed token via a fake repository, and
   returns a `download_url` starting with `/api/enterprise-ai/artifacts/download/`.

```typescript
import request from 'supertest';
import { describe, expect, it } from 'vitest';

import { createInternalServer } from '../src/internalServer.js';

function makeDeps(workDir: string) {
  return {
    verifySessionToken: async (input: { sessionId: string; token: string }) =>
      input.token === 'good-token'
        ? { id: input.sessionId, companyId: 'company-1', workDir }
        : null,
    queryGateway: { async runReadonlyQuery(): Promise<never> { throw new Error('not used'); } },
    fileWorkbench: {
      artifactRoot: `${workDir}-artifacts`,
      downloadTokenTtlHours: 24,
      publicBaseUrl: '/api/enterprise-ai',
    },
  };
}

describe('internal file workbench endpoints', () => {
  it('rejects file workbench calls with invalid session token', async () => {
    const app = createInternalServer(makeDeps('/tmp/unused') as never);

    const response = await request(app)
      .post('/internal/files/export-rows')
      .set('authorization', 'Bearer bad-token')
      .send({ session_id: 'session-1', format: 'csv', filename: 'a.csv', rows: [] });

    expect(response.status).toBe(401);
  });

  it('ignores body work_dir and writes into the session workDir', async () => {
    // mkdtemp a workDir with outputs/, pass a malicious work_dir in the body,
    // assert the file lands under the session workDir and the malicious path
    // stays empty.
  });
});
```

- [ ] **Step 6: Implement internal endpoints**

Modify `finance-agents/enterprise_ai_assistant/src/internalServer.ts`. Deps
gain a `fileWorkbench` group and an artifact repository:

```typescript
fileWorkbench?: {
  artifactRoot: string;
  downloadTokenTtlHours: number;
  publicBaseUrl: string;
};
artifactRepository?: ArtifactRepository;
```

Schemas — note there is NO `work_dir` field anywhere:

```typescript
const exportRowsSchema = z.object({
  session_id: z.string().min(1),
  format: z.enum(['csv', 'xlsx']),
  filename: z.string().min(1),
  description: z.string().optional().default(''),
  rows: z.array(z.record(z.unknown())).max(100_000),
});

const inspectFilesSchema = z.object({
  session_id: z.string().min(1),
});

const fillTemplateSchema = z.object({
  session_id: z.string().min(1),
  template_relative_path: z.string().min(1),
  filename: z.string().min(1),
  placeholders: z.record(z.union([z.string(), z.number()])),
  description: z.string().optional().default(''),
});

const registerArtifactSchema = z.object({
  session_id: z.string().min(1),
  run_id: z.string().min(1),
  relative_output_path: z.string().min(1),
  output_kind: z.enum(['query_export', 'file_transform', 'template_fill', 'diff_output', 'summary_output']),
});
```

Shared auth helper (mirrors `/internal/query`): extract bearer token, call
`deps.verifySessionToken`, use the returned `session.workDir` for all path
resolution. Endpoints:

- `POST /internal/files/inspect` → `readFileManifest(session.workDir)`,
  respond `{ success: true, manifest }`.
- `POST /internal/files/export-rows` → `exportRowsToCsv/Xlsx({ workDir: session.workDir, ... })`,
  respond `{ success: true, output }`.
- `POST /internal/files/fill-xlsx-template-basic` →
  `fillXlsxTemplateBasic({ workDir: session.workDir, templateRelativePath, ... })`;
  the helper itself validates the template path resolves under
  `session.workDir/inputs/` and throws `invalid template path` otherwise → 400.
- `POST /internal/artifacts/register` → requires `deps.artifactRepository` and
  `deps.fileWorkbench` (503 if absent); calls `registerGeneratedArtifact` with
  the session workDir and configured artifact root/TTL/base URL; responds
  `{ success: true, artifact: { artifact_id, filename, content_type, size_bytes, download_url, expires_at } }`.

Wrap each handler body in try/catch → 400 with the error message for path
validation errors, 500 for unexpected ones. All file operations must be awaited
inside the handler so failures map to HTTP status codes.

In `fillXlsxTemplateBasic` (Task 5 Step 3 export tools), replace the bare
`path.resolve` with containment validation:

```typescript
const templatePath = path.resolve(input.workDir, input.templateRelativePath);
const inputsRoot = path.join(path.resolve(input.workDir), 'inputs');
if (templatePath !== inputsRoot && !templatePath.startsWith(`${inputsRoot}${path.sep}`)) {
  throw new Error('invalid template path');
}
```

- [ ] **Step 7: Verify tests pass**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/fileWorkbenchExportTools.test.ts tests/internalFileWorkbench.test.ts
```

Expected: all tests pass.

- [ ] **Step 8: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/file-workbench/exportTools.ts \
  finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts \
  finance-agents/enterprise_ai_assistant/src/db/sessionRepository.ts \
  finance-agents/enterprise_ai_assistant/src/internalServer.ts \
  finance-agents/enterprise_ai_assistant/tests/fileWorkbenchExportTools.test.ts \
  finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts
git commit -m "feat: add enterprise ai internal file tools"
```

---

## Task 6: Agent Context And Runtime Permissions

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/runtime/types.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/runtime/claudeAgentRuntime.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/server.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/claudeAgentRuntime.test.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/health.test.ts`

- [ ] **Step 1: Write failing context writer test**

Append to `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts`:

```typescript
it('writes file workbench helper instructions and tool wrapper', async () => {
  const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-file-context-'));
  try {
    const workspace = buildWorkspacePaths({
      workRoot: root,
      companyId: 'company-1',
      sessionId: 'session-1',
    });

    await ensureWorkspace(workspace);
    await writeSessionContext({
      workspace,
      question: '导出Excel',
      internalUrl: 'http://127.0.0.1:8201',
    });

    const context = await readFile(join(workspace.workDir, 'context.md'), 'utf-8');
    const fileTool = await readFile(join(workspace.workDir, 'tools', 'file_workbench.mjs'), 'utf-8');
    const manifest = await readFile(join(workspace.workDir, 'tools', 'file_manifest.json'), 'utf-8');

    expect(context).toContain('File Workbench');
    expect(fileTool).toContain('/internal/files/export-rows');
    expect(fileTool).toContain('/internal/artifacts/register');
    expect(JSON.parse(manifest)).toEqual({ version: 1, files: [] });
  } finally {
    await rm(root, { force: true, recursive: true });
  }
});
```

- [ ] **Step 2: Write failing permission tests**

Append to `finance-agents/enterprise_ai_assistant/tests/claudeAgentRuntime.test.ts`:

```typescript
it('restricts reads and writes to file workbench directories', async () => {
  await expect(
    decideClaudeAgentToolPermission('Read', {
      file_path: '/tmp/work/inputs/source.csv',
    }, '/tmp/work'),
  ).resolves.toMatchObject({ behavior: 'allow' });

  await expect(
    decideClaudeAgentToolPermission('Write', {
      file_path: '/tmp/work/outputs/report.xlsx',
    }, '/tmp/work'),
  ).resolves.toMatchObject({ behavior: 'allow' });

  await expect(
    decideClaudeAgentToolPermission('Write', {
      file_path: '/tmp/work/inputs/source.csv',
    }, '/tmp/work'),
  ).resolves.toMatchObject({ behavior: 'deny' });
});

it('allows file workbench helper commands', async () => {
  await expect(
    decideClaudeAgentToolPermission('Bash', {
      command: 'node tools/file_workbench.mjs inspect-files',
    }, '/tmp/work'),
  ).resolves.toMatchObject({ behavior: 'allow' });

  await expect(
    decideClaudeAgentToolPermission('Bash', {
      command: 'ls inputs outputs results scripts',
    }, '/tmp/work'),
  ).resolves.toMatchObject({ behavior: 'allow' });
});
```

- [ ] **Step 3: Run tests to verify failure**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/workspace.test.ts tests/claudeAgentRuntime.test.ts
```

Expected: `FAIL` because context and runtime permission updates are not implemented.

- [ ] **Step 4: Update runtime request to include run id**

Modify `finance-agents/enterprise_ai_assistant/src/runtime/types.ts`:

```typescript
export interface RuntimeRequest {
  sessionId: string;
  runId: string;
  companyId: string;
  userId: string;
  prompt: string;
  model: string;
  providerSessionId?: string;
  homeDir: string;
  workDir: string;
  env: Record<string, string>;
}
```

Modify `finance-agents/enterprise_ai_assistant/src/server.ts` where `deps.runtime.run` is called:

```typescript
for await (const event of deps.runtime.run({
  sessionId: session.id,
  runId,
  companyId: user.companyId,
  userId: user.userId,
  prompt: parsed.data.message,
  model,
  providerSessionId: session.providerSessionId,
  homeDir: session.homeDir,
  workDir: session.workDir,
  env: {
    ENTERPRISE_AI_SESSION_TOKEN: session.sessionToken,
  },
})) {
```

- [ ] **Step 5: Write file workbench tool wrapper**

Modify `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts` with a `FILE_WORKBENCH_TOOL` string:

```typescript
const FILE_WORKBENCH_TOOL = `import { pathToFileURL } from 'node:url';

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
  exportRows: (input) => call('/internal/files/export-rows', input),
  fillXlsxTemplateBasic: (input) => call('/internal/files/fill-xlsx-template-basic', input),
  registerOutput: (input) => call('/internal/artifacts/register', input),
};

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const command = process.argv[2];
  if (command === 'inspect-files') {
    fileWorkbench.inspectFiles().then((result) => console.log(JSON.stringify(result, null, 2)));
  } else {
    console.error('Usage: node tools/file_workbench.mjs inspect-files');
    process.exit(2);
  }
}
`;
```

Update `CONTEXT_MD` to include:

```text
# File Workbench

Uploaded files are listed in tools/file_manifest.json and stored under inputs/.
Generated files must be written under outputs/ and registered through tools/file_workbench.mjs before being mentioned as downloadable.
Use xlsx or csv outputs only. If written explanation is needed, put it in a summary sheet or description rows inside the generated xlsx/csv.
Simple export or comparison tasks may execute directly. For complex tasks involving multiple source files plus template fill, multiple templates, unclear matching keys, unclear amount/date semantics, or low-confidence field mapping, first reply with an execution plan and ask the user to confirm before generating final files.
```

Update `writeSessionContext` to write an empty manifest and the file tool:

```typescript
writeFile(join(toolsDir, 'file_workbench.mjs'), FILE_WORKBENCH_TOOL, 'utf-8'),
writeFile(join(toolsDir, 'file_manifest.json'), JSON.stringify({ version: 1, files: [] }, null, 2), { flag: 'wx' }).catch((error) => {
  if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
}),
```

- [ ] **Step 6: Update runtime environment and permissions**

Modify `buildClaudeAgentEnvironment`:

```typescript
ENTERPRISE_AI_RUN_ID: request.runId,
```

Modify `decideClaudeAgentToolPermission` to use `canReadWorkspacePath` and `canWriteWorkspacePath`:

```typescript
if (toolName === 'Read') {
  const filePath = asString(input.file_path || input.filePath || input.path);
  return filePath && canReadWorkspacePath(workDir, filePath)
    ? { behavior: 'allow', updatedInput: input }
    : deny('只能读取当前会话工作目录中的上下文、工具、输入文件和结果文件。');
}

if (toolName === 'Write') {
  const filePath = asString(input.file_path || input.filePath || input.path);
  return filePath && canWriteWorkspacePath(workDir, filePath)
    ? { behavior: 'allow', updatedInput: input }
    : deny('只能写入当前会话工作目录中的 scripts、results 和 outputs。');
}
```

Update `isAllowedAnalysisCommand` to include:

```typescript
/^node\s+tools\/file_workbench\.mjs(?:\s|$)/,
/^ls(?:\s+(?:-la|-l|-a|\.|inputs|outputs|results|scripts|tools))*$/,
/^mkdir\s+-p\s+(?:outputs|results|scripts)(?:\/[A-Za-z0-9._/-]+)?(?:\s|$)/,
```

- [ ] **Step 7: Surface registered artifacts to the chat stream and history**

Artifact cards must not depend on the agent mentioning URLs in text. After the
runtime loop in `server.ts` (same place the final answer is persisted):

1. Add an `ArtifactRepository.listFileArtifactsByRun(runId)` method returning
   `{ id, storageRef, originalFilename, contentType, sizeBytes, expiresAt }`
   for rows with `artifact_type = 'file'`.
2. For each row, mint a fresh download token
   (`createDownloadToken`/`hashDownloadToken`/`createDownloadToken` repository
   insert, TTL from config) and build the payload:

```typescript
const artifactPayloads = await Promise.all(fileArtifacts.map(async (artifact) => {
  const token = createDownloadToken();
  await deps.artifactRepository!.createDownloadToken({
    artifactId: artifact.id,
    tokenHash: hashDownloadToken(token),
    expiresAt: expiresAtFromNow(deps.config.downloadTokenTtlHours || 24),
  });
  return {
    filename: artifact.originalFilename,
    content_type: artifact.contentType,
    size_bytes: artifact.sizeBytes,
    download_url: `${deps.config.publicBaseUrl || '/api/enterprise-ai'}/artifacts/download/${token}`,
    expires_at: expiresAtFromNow(deps.config.downloadTokenTtlHours || 24),
  };
}));
```

3. Stream one event per payload before `done`:
   `stream.write({ type: 'artifact', payload })`.
4. Persist `artifacts: artifactPayloads` inside the assistant message
   `metadata` so history rendering shows the same cards. (Note: the download
   URL embeds a token; it is stored in message metadata by design — same
   24-hour expiry as the link the user already received.)
5. Extend the `StreamEvent` type union with `type: 'artifact'` and `payload`.

Add a server test: fake runtime + fake artifact repository returning one file
artifact → assert exactly one `artifact` stream event and message metadata
containing `artifacts[0].download_url` with the `/api/enterprise-ai` prefix.

- [ ] **Step 8: Verify tests pass**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test -- tests/workspace.test.ts tests/claudeAgentRuntime.test.ts tests/health.test.ts
```

Expected: all tests pass.

- [ ] **Step 9: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts \
  finance-agents/enterprise_ai_assistant/src/runtime/types.ts \
  finance-agents/enterprise_ai_assistant/src/runtime/claudeAgentRuntime.ts \
  finance-agents/enterprise_ai_assistant/src/artifacts/artifactRepository.ts \
  finance-agents/enterprise_ai_assistant/src/server.ts \
  finance-agents/enterprise_ai_assistant/src/types.ts \
  finance-agents/enterprise_ai_assistant/tests/workspace.test.ts \
  finance-agents/enterprise_ai_assistant/tests/claudeAgentRuntime.test.ts \
  finance-agents/enterprise_ai_assistant/tests/health.test.ts
git commit -m "feat: expose file workbench to enterprise ai runtime"
```

---

## Task 7: Frontend Uploads And Artifact Cards

**Files:**
- Modify: `finance-web/src/enterprise-ai/types.ts`
- Modify: `finance-web/src/enterprise-ai/enterpriseAiApi.ts`
- Modify: `finance-web/src/App.tsx`
- Modify: `finance-web/src/components/ChatArea.tsx`
- Modify: `finance-web/src/components/MessageBubble.tsx`
- Modify: `finance-web/src/enterprise-ai/__tests__/enterpriseAiApi.test.ts`
- Create: `finance-web/tests/components/enterprise-ai-artifact-card.spec.tsx`
- Create: `finance-web/tests/components/enterprise-ai-upload.spec.tsx`

- [ ] **Step 1: Write failing API tests**

Append to `finance-web/src/enterprise-ai/__tests__/enterpriseAiApi.test.ts`:

```typescript
import { uploadEnterpriseAiFile } from '../enterpriseAiApi';

it('uploads enterprise AI files with chat session id', async () => {
  const fetchMock = vi.fn(async () =>
    new Response(JSON.stringify({
      success: true,
      file: { fileId: 'file-1', originalFilename: 'orders.csv', sheets: [] },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
  );
  vi.stubGlobal('fetch', fetchMock);

  const file = new File(['订单号,金额\nA1,10\n'], 'orders.csv', { type: 'text/csv' });
  const result = await uploadEnterpriseAiFile({
    authToken: 'token-1',
    chatSessionId: 'chat-1',
    file,
  });

  expect(result.file.fileId).toBe('file-1');
  expect(fetchMock).toHaveBeenCalledWith(
    '/api/enterprise-ai/uploads',
    expect.objectContaining({
      method: 'POST',
      headers: { Authorization: 'Bearer token-1' },
    }),
  );
});

it('sends selected file ids when streaming enterprise AI chat', async () => {
  const fetchMock = vi.fn(async () =>
    new Response(streamFromChunks(['{"type":"done"}\n']), { status: 200 }),
  );
  vi.stubGlobal('fetch', fetchMock);

  await streamEnterpriseAiChat({
    authToken: 'token-1',
    chatSessionId: 'chat-1',
    message: '整理这个文件',
    fileIds: ['file-1'],
    onEvent: vi.fn(),
    onError: vi.fn(),
    onDone: vi.fn(),
  });

  expect(fetchMock).toHaveBeenCalledWith(
    '/api/enterprise-ai/chat/stream',
    expect.objectContaining({
      body: JSON.stringify({ chatSessionId: 'chat-1', message: '整理这个文件', fileIds: ['file-1'] }),
    }),
  );
});
```

- [ ] **Step 2: Run API tests to verify failure**

Run:

```bash
cd finance-web
npm test -- src/enterprise-ai/__tests__/enterpriseAiApi.test.ts
```

Expected: `FAIL` because `uploadEnterpriseAiFile` and `fileIds` do not exist.

- [ ] **Step 3: Implement frontend types and API**

Modify `finance-web/src/enterprise-ai/types.ts`:

```typescript
export interface EnterpriseAiUploadedFile {
  fileId: string;
  originalFilename: string;
  contentType: string;
  sizeBytes: number;
  roleHint: 'source' | 'template' | 'unknown';
  sheets: Array<{
    name: string;
    rowCount: number;
    columnCount: number;
    headers: string[];
  }>;
}

export interface EnterpriseAiArtifactPayload {
  filename: string;
  content_type: string;
  size_bytes: number;
  download_url: string;
  expires_at: string;
}

export interface EnterpriseAiStreamEvent {
  // existing fields... type union gains 'artifact'
  payload?: EnterpriseAiArtifactPayload | Record<string, unknown>;
}
```

Artifact cards render from two sources with identical payload shape: live
`{ type: 'artifact', payload }` stream events (Task 6 Step 7), and
`metadata.artifacts` on persisted assistant messages for history.

```typescript
```

Modify `finance-web/src/enterprise-ai/enterpriseAiApi.ts`:

```typescript
export interface EnterpriseAiUploadOptions {
  authToken: string;
  chatSessionId: string;
  file: File;
}

export async function uploadEnterpriseAiFile(options: EnterpriseAiUploadOptions): Promise<{
  success: true;
  file: EnterpriseAiUploadedFile;
}> {
  const form = new FormData();
  form.append('chatSessionId', options.chatSessionId);
  form.append('file', options.file);
  const response = await fetch('/api/enterprise-ai/uploads', {
    method: 'POST',
    headers: { Authorization: `Bearer ${options.authToken}` },
    body: form,
  });
  const payload = await response.json();
  if (!response.ok || !payload.success) {
    throw new Error(payload.error || '文件上传失败');
  }
  return payload;
}
```

Extend `EnterpriseAiStreamOptions`:

```typescript
fileIds?: string[];
```

Update stream body:

```typescript
body: JSON.stringify({ chatSessionId, message, fileIds: options.fileIds || [] }),
```

- [ ] **Step 4: Implement UI upload and artifact card**

Update `finance-web/src/App.tsx` to keep uploaded file state by enterprise AI chat session:

```typescript
const [enterpriseAiUploadedFiles, setEnterpriseAiUploadedFiles] = useState<EnterpriseAiUploadedFile[]>([]);
```

When invoking `streamEnterpriseAiChat`, pass:

```typescript
fileIds: enterpriseAiUploadedFiles.map((file) => file.fileId),
```

Update `finance-web/src/components/ChatArea.tsx` with a file input shown for enterprise AI conversations:

```tsx
<input
  type="file"
  accept=".csv,.xlsx"
  multiple
  onChange={(event) => onEnterpriseAiFilesSelected?.(Array.from(event.target.files || []))}
/>
```

Use existing project styling conventions instead of adding a landing-page style upload area.

Update `finance-web/src/components/MessageBubble.tsx` to render artifact cards when a stream event/message metadata includes artifact payload:

```tsx
<a href={artifact.download_url} target="_blank" rel="noreferrer">
  下载 {artifact.filename}
</a>
```

Render expiration text:

```tsx
有效期至 {new Date(artifact.expires_at).toLocaleString()}
```

- [ ] **Step 5: Add component tests**

Create `finance-web/tests/components/enterprise-ai-artifact-card.spec.tsx` asserting a message with artifact payload renders a download link and expiration.

Create `finance-web/tests/components/enterprise-ai-upload.spec.tsx` asserting selecting a CSV calls the upload handler and shows the uploaded filename.

- [ ] **Step 6: Run frontend tests**

Run:

```bash
cd finance-web
npm test -- src/enterprise-ai/__tests__/enterpriseAiApi.test.ts \
  tests/components/enterprise-ai-artifact-card.spec.tsx \
  tests/components/enterprise-ai-upload.spec.tsx
```

Expected: all tests pass.

- [ ] **Step 7: Commit**

```bash
git add finance-web/src/enterprise-ai/types.ts \
  finance-web/src/enterprise-ai/enterpriseAiApi.ts \
  finance-web/src/App.tsx \
  finance-web/src/components/ChatArea.tsx \
  finance-web/src/components/MessageBubble.tsx \
  finance-web/src/enterprise-ai/__tests__/enterpriseAiApi.test.ts \
  finance-web/tests/components/enterprise-ai-artifact-card.spec.tsx \
  finance-web/tests/components/enterprise-ai-upload.spec.tsx
git commit -m "feat: add enterprise ai upload and artifact UI"
```

---

## Task 8: End-To-End Verification And Service Restart

**Files:**
- No planned file changes. This task only runs verification commands and manual UAT.

- [ ] **Step 1: Run enterprise assistant unit suite**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm test
```

Expected: all enterprise AI tests pass.

- [ ] **Step 2: Run finance-mcp migration tests**

Run:

```bash
.venv/bin/python -m pytest \
  finance-mcp/tests/test_enterprise_ai_migration_sql.py \
  finance-mcp/tests/test_enterprise_ai_context_pack_migration_sql.py \
  finance-mcp/tests/test_enterprise_ai_file_workbench_migration_sql.py -q
```

Expected: all listed tests pass.

- [ ] **Step 3: Run frontend targeted tests**

Run:

```bash
cd finance-web
npm test -- src/enterprise-ai/__tests__/enterpriseAiApi.test.ts \
  tests/components/enterprise-ai-artifact-card.spec.tsx \
  tests/components/enterprise-ai-upload.spec.tsx \
  tests/components/enterprise-ai-final-answer-table.spec.tsx
```

Expected: all listed tests pass.

- [ ] **Step 4: Build changed packages**

Run:

```bash
cd finance-agents/enterprise_ai_assistant
npm run build
cd ../../finance-web
npm run build
```

Expected: both builds exit `0`.

- [ ] **Step 5: Restart local services**

Run from repo root:

```bash
./START_ALL_SERVICES.sh
```

Expected:

- `finance-mcp` health passes.
- `data-agent` health passes.
- `enterprise_ai_assistant` ready check passes.
- `finance-web` starts on port `5173`.
- only one enterprise-ai service instance owns ports `8200` and `8201`.

- [ ] **Step 6: Manual UAT**

Use the web UI at `http://localhost:5173`:

1. Ask a normal enterprise AI question without files, such as `6月各店铺收入是多少？`.
   - Expected: normal question answering still works.
2. Upload a CSV with columns `订单号,金额`, ask `把这个文件整理成 Excel，并加一页说明`.
   - Expected: assistant returns a downloadable XLSX artifact card.
3. Upload two CSV files with overlapping `订单号`, ask `按订单号找差异，输出差异表`.
   - Expected: assistant returns a downloadable CSV or XLSX artifact with difference rows and description content.
4. Upload one simple `.xlsx` template containing `{{month}}`, ask `填充月份为2026-06并生成新Excel`.
   - Expected: assistant returns a downloadable filled XLSX, original template unchanged.

- [ ] **Step 7: Finish verification**

Run:

```bash
git status --short
```

Expected: only intentional file-workbench changes from the previous tasks are present. If Task 8 exposed a new bug, stop and write a small failing test for that bug before changing production code.

---

## Self-Review Checklist

- Spec coverage:
  - Same chat entry: Task 7.
  - `xlsx/csv` generated artifacts: Tasks 3, 5, 7.
  - Uploaded files: Task 4.
  - Basic uploaded `.xlsx` template fill: Task 5.
  - 24-hour temporary download links: Tasks 1 and 3.
  - Agent scripting with bounded paths: Tasks 2 and 6.
  - No `docx`: Task 5 uses only CSV/XLSX, and Task 6 instructs explanations to stay inside CSV/XLSX.
  - Plan confirmation path: Task 6 adds runtime instructions that require the agent to ask for confirmation before complex file/template tasks execute.
- Placeholder scan: no placeholder markers or unspecified implementation steps remain.
- Type consistency:
  - `fileId`, `roleHint`, `relativePath`, `downloadUrl`, `expiresAt`, `runId`, and `sessionId` are used consistently across backend and frontend plan steps.
