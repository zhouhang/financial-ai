import { mkdtemp, readFile, rm } from 'node:fs/promises';
import type { Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

import { describe, expect, it } from 'vitest';

import { createInternalServer, type InternalServerDeps } from '../src/internalServer.js';
import type { ReconDataAgentClient } from '../src/capabilities/reconciliation/dataAgentClient.js';
import { writeSessionContext } from '../src/sessions/contextWriter.js';
import { buildWorkspacePaths, ensureWorkspace } from '../src/sessions/workspace.js';

describe('reconciliation session context', () => {
  it('writes reconciliation instructions and helper tool into the session workspace', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-recon-context-'));
    try {
      const workspace = buildWorkspacePaths({
        workRoot: root,
        companyId: 'company-1',
        sessionId: 'session-1',
      });
      await ensureWorkspace(workspace);

      await writeSessionContext({
        workspace,
        question: '帮我核对万游六月订单和收支',
        internalUrl: 'http://127.0.0.1:8201',
      });

      const context = await readFile(join(workspace.workDir, 'context.md'), 'utf-8');
      const reconTool = await readFile(join(workspace.workDir, 'tools', 'recon.mjs'), 'utf-8');

      expect(context).toContain('# Reconciliation Capability');
      expect(context).toContain('Do not trigger collection');
      expect(context).toContain('tools/recon.mjs');
      expect(reconTool).toContain('listSchemes');
      expect(reconTool).toContain('/internal/capabilities/recon/run-scheme');
      expect(reconTool).toContain('/internal/capabilities/recon/runs/');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('returns business payloads from generated recon tool calls', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-recon-tool-'));
    const originalEnv = {
      ENTERPRISE_AI_INTERNAL_URL: process.env.ENTERPRISE_AI_INTERNAL_URL,
      ENTERPRISE_AI_SESSION_ID: process.env.ENTERPRISE_AI_SESSION_ID,
      ENTERPRISE_AI_RUN_ID: process.env.ENTERPRISE_AI_RUN_ID,
      ENTERPRISE_AI_SESSION_TOKEN: process.env.ENTERPRISE_AI_SESSION_TOKEN,
    };
    let server: Server | null = null;
    try {
      const workspace = buildWorkspacePaths({
        workRoot: root,
        companyId: 'company-1',
        sessionId: 'session-1',
      });
      await ensureWorkspace(workspace);
      await writeSessionContext({
        workspace,
        question: '帮我核对万游六月订单和收支',
        internalUrl: 'http://127.0.0.1:8201',
      });

      const client: ReconDataAgentClient = {
        async listSchemes() {
          return { success: true, schemes: [] };
        },
        async checkReadiness() {
          return { success: true };
        },
        async runScheme() {
          return { success: false, status: 'data_incomplete' };
        },
        async getRun() {
          return { success: true, run: { id: 'run-1' } };
        },
      };
      const deps: InternalServerDeps = {
        verifySessionToken: async (input: { sessionId: string; token: string }) =>
          input.sessionId === 'session-1' && input.token === 'good-token'
            ? { id: 'session-1', companyId: 'company-1', workDir: workspace.workDir }
            : null,
        queryGateway: {
          async runReadonlyQuery(): Promise<never> {
            throw new Error('not used');
          },
        },
        reconciliation: client,
      };
      const app = createInternalServer(deps);
      server = app.listen(0, '127.0.0.1');
      await new Promise<void>((resolve) => server.once('listening', resolve));
      const address = server.address() as AddressInfo;

      process.env.ENTERPRISE_AI_INTERNAL_URL = `http://127.0.0.1:${address.port}`;
      process.env.ENTERPRISE_AI_SESSION_ID = 'session-1';
      process.env.ENTERPRISE_AI_RUN_ID = 'enterprise-run-1';
      process.env.ENTERPRISE_AI_SESSION_TOKEN = 'good-token';
      const reconModule = await import(
        `${pathToFileURL(join(workspace.workDir, 'tools', 'recon.mjs')).href}?case=business-payload`
      );
      const result = await reconModule.recon.runScheme({
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: { start: '2026-06-01', end_exclusive: '2026-07-01' },
        question: '核对万游六月订单和收支',
      });

      expect(result).toMatchObject({ success: false, status: 'data_incomplete' });
      expect(result.business_message).toContain('最终答案：');
      expect(result.business_message).not.toContain('自动采集');
    } finally {
      if (server?.listening) {
        await new Promise<void>((resolve, reject) => {
          server?.close((error) => (error ? reject(error) : resolve()));
        });
      }
      process.env.ENTERPRISE_AI_INTERNAL_URL = originalEnv.ENTERPRISE_AI_INTERNAL_URL;
      process.env.ENTERPRISE_AI_SESSION_ID = originalEnv.ENTERPRISE_AI_SESSION_ID;
      process.env.ENTERPRISE_AI_RUN_ID = originalEnv.ENTERPRISE_AI_RUN_ID;
      process.env.ENTERPRISE_AI_SESSION_TOKEN = originalEnv.ENTERPRISE_AI_SESSION_TOKEN;
      await rm(root, { force: true, recursive: true });
    }
  });
});
