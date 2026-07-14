import { Save, X } from 'lucide-react';

import { BrowserCollectionPolicyFields } from './browserCollection/BrowserCollectionPolicyFields';
import type { BrowserCollectionPolicyFormValue } from './browserCollectionPolicy';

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
          <BrowserCollectionPolicyFields
            value={value}
            onChange={onChange}
            disabled={submitting}
          />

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
