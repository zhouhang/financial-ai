import {
  AlertCircle,
  Brain,
  Calculator,
  CheckCircle2,
  Circle,
  ClipboardCheck,
  Database,
  ListChecks,
  Loader2,
} from 'lucide-react';

import { ENTERPRISE_AI_STAGE_LABELS, getEnterpriseAiStageText } from './presentation';
import type { EnterpriseAiStage, EnterpriseAiStageEntry } from './types';

interface EnterpriseAiStageTimelineProps {
  currentStage: EnterpriseAiStage | null;
  stages: EnterpriseAiStageEntry[] | EnterpriseAiStage[];
}

const STAGE_ICONS = {
  understanding: Brain,
  planning: ListChecks,
  querying: Database,
  coding: Calculator,
  running: Calculator,
  summarizing: ClipboardCheck,
  done: CheckCircle2,
  error: AlertCircle,
} satisfies Record<EnterpriseAiStage, typeof Circle>;

function normalizeStages(stages: EnterpriseAiStageEntry[] | EnterpriseAiStage[]): EnterpriseAiStage[] {
  return stages.map((entry) => (typeof entry === 'string' ? entry : entry.stage));
}

function findStageEntry(
  stages: EnterpriseAiStageEntry[] | EnterpriseAiStage[],
  stage: EnterpriseAiStage,
): EnterpriseAiStageEntry | null {
  const found = stages.find((entry) => (typeof entry === 'string' ? entry : entry.stage) === stage);
  return found && typeof found !== 'string' ? found : null;
}

export default function EnterpriseAiStageTimeline({
  currentStage,
  stages,
}: EnterpriseAiStageTimelineProps) {
  const visibleStages = normalizeStages(stages);
  if (visibleStages.length === 0 && !currentStage) {
    return null;
  }

  const orderedStages = Array.from(new Set([...visibleStages, currentStage].filter(Boolean))) as EnterpriseAiStage[];

  const currentText = currentStage
    ? getEnterpriseAiStageText(currentStage, findStageEntry(stages, currentStage)?.text)
    : '';

  return (
    <div className="rounded-lg border border-border bg-surface p-3" aria-label="分析阶段">
      {currentStage && currentStage !== 'done' && currentStage !== 'error' && (
        <div role="status" className="mb-3 flex items-center gap-2 text-sm text-blue-700">
          <Loader2 className="h-4 w-4 animate-spin" />
          <span className="font-medium">{currentText}</span>
        </div>
      )}
      <div className="space-y-2">
        {orderedStages.map((stage) => {
          const Icon = STAGE_ICONS[stage] ?? Circle;
          const isCurrent = stage === currentStage;
          const isError = stage === 'error';
          const isDone = stage === 'done';
          return (
            <div
              key={stage}
              className={`grid min-h-9 grid-cols-[24px_1fr] items-center gap-2 rounded-md border px-2.5 py-2 text-sm ${
                isCurrent
                  ? 'border-blue-200 bg-blue-50 text-blue-700'
                  : 'border-border-subtle bg-surface-secondary text-text-secondary'
              } ${isError ? 'border-red-200 bg-red-50 text-red-700' : ''} ${
                isDone ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : ''
              }`}
            >
              <span className="flex h-6 w-6 items-center justify-center rounded-md bg-surface text-current">
                {isCurrent && !isDone && !isError ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Icon className="h-3.5 w-3.5" />
                )}
              </span>
              <span className="min-w-0 truncate font-medium">{ENTERPRISE_AI_STAGE_LABELS[stage]}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
