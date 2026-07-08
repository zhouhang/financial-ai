import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import { validateBinding } from '../src/answerTrust/metricBindings.js';

const fixturePath = resolve(
  __dirname,
  '../../../finance-mcp/tests/fixtures/semantic_binding_contract.json',
);
const fixture = JSON.parse(readFileSync(fixturePath, 'utf-8')) as {
  columns: string[];
  cases: Array<{ name: string; binding: unknown; expect: 'accept' | 'reject' }>;
};

describe('semantic binding cross-language contract', () => {
  for (const c of fixture.cases) {
    it(c.name, () => {
      const result = validateBinding(c.binding, fixture.columns);
      const actual = result.ok ? 'accept' : 'reject';
      expect(actual, `ts=${actual} 期望=${c.expect}${result.ok ? '' : ` (${(result as { reason: string }).reason})`}`).toBe(c.expect);
    });
  }
});
