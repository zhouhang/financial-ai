import { Save, X } from 'lucide-react';

import type { BrowserCollectionPolicyFormValue } from './browserCollectionPolicy';
import type { ReactNode } from 'react';

interface BrowserCollectionPolicyDialogProps {
  title: string;
  value: BrowserCollectionPolicyFormValue;
  submitting: boolean;
  error: string;
  onChange: (value: BrowserCollectionPolicyFormValue) => void;
  onCancel: () => void;
  onSubmit: () => void;
}

export function BrowserCollectionPolicyDialog({
  title,
  value,
  submitting,
  error,
  onChange,
  onCancel,
  onSubmit,
}: BrowserCollectionPolicyDialogProps) {
  const update = (patch: Partial<BrowserCollectionPolicyFormValue>) => {
    onChange({ ...value, ...patch });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4 py-6">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="browser-collection-policy-dialog-title"
        className="flex max-h-[88vh] w-full max-w-2xl flex-col rounded-2xl border border-border bg-surface shadow-xl"
      >
        <div className="flex items-center justify-between gap-3 border-b border-border px-5 py-4">
          <h3 id="browser-collection-policy-dialog-title" className="text-base font-semibold text-text-primary">
            {title}
          </h3>
          <button
            type="button"
            onClick={onCancel}
            disabled={submitting}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-text-secondary hover:bg-surface-secondary disabled:opacity-60"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="space-y-4 overflow-y-auto px-5 py-4">
          <label className="flex items-center gap-2 text-sm font-medium text-text-primary">
            <input
              type="checkbox"
              checked={value.enabled}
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
                onChange={(event) => update({ readyAfter: event.target.value })}
                className="mt-2 w-full rounded-xl border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300"
              />
            </PolicyField>
            <PolicyField label="空结果重试截止">
              <input
                aria-label="空结果重试截止"
                type="time"
                value={value.retryUntil}
                onChange={(event) => update({ retryUntil: event.target.value })}
                className="mt-2 w-full rounded-xl border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300"
              />
            </PolicyField>
            <PolicyField label="打散窗口分钟">
              <input
                aria-label="打散窗口分钟"
                type="number"
                min={0}
                max={1440}
                value={value.windowMinutes}
                onChange={(event) => update({ windowMinutes: Number(event.target.value) })}
                className="mt-2 w-full rounded-xl border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300"
              />
            </PolicyField>
            <PolicyField label="回看天数">
              <input
                aria-label="回看天数"
                type="number"
                min={1}
                max={31}
                value={value.lookbackDays}
                onChange={(event) => update({ lookbackDays: Number(event.target.value) })}
                className="mt-2 w-full rounded-xl border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300"
              />
            </PolicyField>
          </div>

          <label className="flex items-center gap-2 text-sm font-medium text-text-primary">
            <input
              type="checkbox"
              checked={value.forceRecollect}
              onChange={(event) => update({ forceRecollect: event.target.checked })}
              className="h-4 w-4 rounded border-border text-blue-600"
            />
            强制重新采集历史成功日期
          </label>

          {error && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-600">
              {error}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onCancel}
              disabled={submitting}
              className="inline-flex items-center rounded-xl border border-border bg-surface px-4 py-2 text-sm font-medium text-text-primary hover:bg-surface-tertiary disabled:opacity-60"
            >
              取消
            </button>
            <button
              type="button"
              onClick={onSubmit}
              disabled={submitting}
              className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-60"
            >
              <Save className="h-4 w-4" />
              保存策略
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function PolicyField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block text-sm font-medium text-text-primary">
      {label}
      {children}
    </label>
  );
}
