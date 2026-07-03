import { describe, expect, it } from 'vitest';

import {
  canReadWorkspacePath,
  canWriteWorkspacePath,
  resolveInputPath,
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
    expect(() => resolveOutputPath(workDir, 'nested/report.xlsx')).toThrow('invalid output path');
  });

  it('resolves template paths under inputs only', () => {
    expect(resolveInputPath(workDir, 'inputs/template.xlsx')).toBe(`${workDir}/inputs/template.xlsx`);
    expect(() => resolveInputPath(workDir, '../secret.xlsx')).toThrow('invalid template path');
    expect(() => resolveInputPath(workDir, '/etc/passwd')).toThrow('invalid template path');
    expect(() => resolveInputPath(workDir, 'outputs/report.xlsx')).toThrow('invalid template path');
    expect(() => resolveInputPath(workDir, 'inputs/../context.md')).toThrow('invalid template path');
  });
});
