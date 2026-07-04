import {
  DEFAULT_DIFF_POLICY,
  type DifferenceClassification,
  type DiffPolicy,
} from './types.js';

export function classifyDifference(input: {
  leftAmount: number | null;
  rightAmount: number | null;
  policy?: DiffPolicy;
}): DifferenceClassification {
  if (!isFiniteNumber(input.leftAmount) || !isFiniteNumber(input.rightAmount)) {
    return { status: 'unavailable', diffAmount: null, diffRate: null };
  }

  const policy = input.policy || DEFAULT_DIFF_POLICY;
  const diffAmount = roundMoney(input.rightAmount - input.leftAmount);
  const base = Math.max(Math.abs(input.leftAmount), Math.abs(input.rightAmount), 1);
  const diffRate = diffAmount / base;
  const absDiff = Math.abs(diffAmount);
  const absRate = Math.abs(diffRate);

  if (absDiff < policy.greenAbs || absRate < policy.greenRate) {
    return { status: 'green', diffAmount, diffRate };
  }
  if (absDiff > policy.redAbs && absRate > policy.redRate) {
    return { status: 'red', diffAmount, diffRate };
  }
  return { status: 'yellow', diffAmount, diffRate };
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function roundMoney(value: number): number {
  return Math.round(value * 100) / 100;
}
