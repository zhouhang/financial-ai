import type { ReactNode } from 'react';

import type { BrowserCollectionPolicyFormValue } from '../browserCollectionPolicy';

interface BrowserCollectionPolicyFieldsProps {
  value: BrowserCollectionPolicyFormValue;
  onChange: (value: BrowserCollectionPolicyFormValue) => void;
  disabled?: boolean;
}

export function BrowserCollectionPolicyFields({
  value,
  onChange,
  disabled = false,
}: BrowserCollectionPolicyFieldsProps) {
  const update = (patch: Partial<BrowserCollectionPolicyFormValue>) => {
    onChange({ ...value, ...patch });
  };

  return (
    <div className="space-y-4">
      <label className="flex items-center gap-2 text-sm font-medium text-text-primary">
        <input
          aria-label="启用每日自动采集"
          type="checkbox"
          checked={value.enabled}
          disabled={disabled}
          onChange={(event) => update({ enabled: event.target.checked })}
          className="h-4 w-4 rounded border-border text-blue-600"
        />
        启用每日自动采集
      </label>

      <div className="grid gap-3 md:grid-cols-2">
        <PolicyField label="最早采集时间">
          <input
            aria-label="最早采集时间"
            type="time"
            value={value.readyAfter}
            disabled={disabled}
            onChange={(event) => update({ readyAfter: event.target.value })}
            className="mt-2 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300 disabled:opacity-60"
          />
        </PolicyField>
        <PolicyField label="空结果重试截止">
          <input
            aria-label="空结果重试截止"
            type="time"
            value={value.retryUntil}
            disabled={disabled}
            onChange={(event) => update({ retryUntil: event.target.value })}
            className="mt-2 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300 disabled:opacity-60"
          />
        </PolicyField>
        <PolicyField label="打散窗口分钟">
          <input
            aria-label="打散窗口分钟"
            type="number"
            min={0}
            max={1440}
            value={value.windowMinutes}
            disabled={disabled}
            onChange={(event) => update({ windowMinutes: Number(event.target.value) })}
            className="mt-2 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300 disabled:opacity-60"
          />
        </PolicyField>
        <PolicyField label="回看天数">
          <input
            aria-label="回看天数"
            type="number"
            min={1}
            max={31}
            value={value.lookbackDays}
            disabled={disabled}
            onChange={(event) => update({ lookbackDays: Number(event.target.value) })}
            className="mt-2 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300 disabled:opacity-60"
          />
        </PolicyField>
        <PolicyField label="优先级">
          <input
            aria-label="优先级"
            type="number"
            min={0}
            max={100}
            value={value.priority}
            disabled={disabled}
            onChange={(event) => update({ priority: Number(event.target.value) })}
            className="mt-2 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300 disabled:opacity-60"
          />
        </PolicyField>
      </div>

      <label className="flex items-center gap-2 text-sm font-medium text-text-primary">
        <input
          aria-label="强制重新采集历史成功日期"
          type="checkbox"
          checked={value.forceRecollect}
          disabled={disabled}
          onChange={(event) => update({ forceRecollect: event.target.checked })}
          className="h-4 w-4 rounded border-border text-blue-600"
        />
        强制重新采集历史成功日期
      </label>
    </div>
  );
}

function PolicyField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block text-xs font-medium text-text-secondary">
      {label}
      {children}
    </label>
  );
}
