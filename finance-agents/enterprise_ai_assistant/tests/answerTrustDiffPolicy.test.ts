import { describe, expect, it } from 'vitest';

import { classifyDifference } from '../src/answerTrust/diffPolicy.js';

describe('classifyDifference', () => {
  it('marks tiny amount or tiny rate differences green', () => {
    expect(classifyDifference({ leftAmount: 277786.89, rightAmount: 277781.82 })).toMatchObject({
      status: 'green',
      diffAmount: -5.07,
    });
    expect(classifyDifference({ leftAmount: 10000000, rightAmount: 10000020 }).status).toBe('green');
  });

  it('marks moderate differences yellow', () => {
    const result = classifyDifference({ leftAmount: 100000, rightAmount: 99800 });

    expect(result.status).toBe('yellow');
    expect(result.diffAmount).toBe(-200);
  });

  it('marks material absolute and relative differences red', () => {
    const result = classifyDifference({ leftAmount: 277786.89, rightAmount: 180000 });

    expect(result.status).toBe('red');
    expect(result.diffAmount).toBe(-97786.89);
    expect(result.diffRate).toBeLessThan(-0.3);
  });

  it('returns unavailable when one side is missing', () => {
    expect(classifyDifference({ leftAmount: null, rightAmount: 100 }).status).toBe('unavailable');
  });
});
