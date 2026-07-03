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

/** 模板路径必须落在 inputs/ 下——路径来自 agent，防 ../ 穿越读任意文件。 */
export function resolveInputPath(workDir: string, relativePath: string): string {
  const inputsRoot = path.join(path.resolve(workDir), 'inputs');
  const target = path.resolve(path.resolve(workDir), String(relativePath || '').trim());
  if (target !== inputsRoot && !target.startsWith(`${inputsRoot}${path.sep}`)) {
    throw new Error('invalid template path');
  }
  return target;
}
