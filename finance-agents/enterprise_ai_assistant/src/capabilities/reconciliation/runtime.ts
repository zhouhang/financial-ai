import type { EnterpriseCapability } from '../types.js';
import {
  classifyReconciliationIntent,
  type ReconciliationIntentMatch,
} from './intent.js';

export function createReconciliationCapability(): EnterpriseCapability<ReconciliationIntentMatch> {
  return {
    key: 'reconciliation',
    classify: classifyReconciliationIntent,
    buildPrompt(context) {
      const dateHint = context.match.dateRange
        ? [
          'Normalized date range hint:',
          `start=${context.match.dateRange.start}`,
          `end_exclusive=${context.match.dateRange.endExclusive}`,
          `end_inclusive=${formatInclusiveEnd(context.match.dateRange.endExclusive)}.`,
        ].join(' ')
        : 'The user did not provide an exact date range, or it is ambiguous. Ask the user for the exact date range before any readiness check or run.';

      return [
        'You are handling an execution-style reconciliation request through the Reconciliation Capability.',
        '',
        'Original user request:',
        '```text',
        escapeFence(context.question),
        '```',
        dateHint,
        '',
        'Mandatory tool path:',
        '- Use the helper module at tools/recon.mjs for all reconciliation actions.',
        '- Do not query business tables with SQL for reconciliation execution.',
        '',
        'Required workflow:',
        '1. Call recon.listSchemes() and inspect the available schemes.',
        '2. Choose the scheme by shop, platform, channel, and business meaning. Do not choose by name similarity alone.',
        '3. Do not create scheduled run plans. Do not use run_plan or execution_run_plan concepts.',
        '4. If the exact date range is missing or ambiguous, ask the user for the exact date range and stop.',
        '5. Check readiness for the chosen scheme and date range before running.',
        '6. Run the scheme only when readiness is complete for all required data sides.',
        '7. Do not trigger collection, background collection, or automatic collection.',
        '8. Do not invent matching logic, scheme internals, cutoff times, diff amounts, anomaly counts, or next actions.',
        '9. If a reconciliation tool result includes business_message, use it as the final answer basis and do not expose raw internal payload fields.',
        '',
        'Final answer requirements:',
        '- Start the final response with "最终答案：".',
        '- Include the scheme name.',
        '- Include the exact date range.',
        '- Present date ranges as inclusive dates in final answers.',
        '- Include the data cutoff.',
        '- Include the diff amount.',
        '- Include the anomaly count.',
        '- Include one concrete next action.',
        '',
        'Forbidden in the final answer:',
        '- queue IDs or queue status',
        '- run_plan or execution_run_plan',
        '- automatic collection promises',
        '- invented reconciliation logic',
      ].join('\n');
    },
  };
}

function escapeFence(text: string): string {
  return text.trim().replace(/```/g, '` ` `');
}

function formatInclusiveEnd(endExclusive: string): string {
  return addDays(endExclusive, -1);
}

function addDays(dateText: string, days: number): string {
  const date = new Date(`${dateText}T00:00:00.000Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return formatDate(date);
}

function formatDate(date: Date): string {
  const year = date.getUTCFullYear();
  const month = String(date.getUTCMonth() + 1).padStart(2, '0');
  const day = String(date.getUTCDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}
