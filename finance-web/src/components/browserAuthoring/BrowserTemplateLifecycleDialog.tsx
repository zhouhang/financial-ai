import { useEffect, useState } from 'react';
import { AlertCircle, Loader2, RefreshCw, RotateCcw, X } from 'lucide-react';

import { listBrowserCollectionTemplates } from '../browserCollection/api';
import type { BrowserSystemTemplateListItem } from '../browserCollection/types';
import { getBrowserTemplateLifecycle, rollbackBrowserTemplateBatch } from './api';

interface Props {
  authToken: string;
  onClose: () => void;
  onRegenerate: (template: BrowserSystemTemplateListItem) => void;
}

export function BrowserTemplateLifecycleDialog({ authToken, onClose, onRegenerate }: Props) {
  const [templates, setTemplates] = useState<BrowserSystemTemplateListItem[]>([]);
  const [selected, setSelected] = useState<BrowserSystemTemplateListItem | null>(null);
  const [lifecycle, setLifecycle] = useState<Record<string, unknown>>({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    listBrowserCollectionTemplates(authToken).then((items) => {
      setTemplates(items);
      setSelected(items[0] || null);
    }).catch((reason) => setError(reason instanceof Error ? reason.message : '模板加载失败')).finally(() => setLoading(false));
  }, [authToken]);

  useEffect(() => {
    if (!selected) return;
    setBusy('load');
    getBrowserTemplateLifecycle(authToken, selected.template_key)
      .then(setLifecycle)
      .catch((reason) => setError(reason instanceof Error ? reason.message : '生命周期加载失败'))
      .finally(() => setBusy(''));
  }, [authToken, selected]);

  const batches = Array.isArray(lifecycle.batches) ? lifecycle.batches as Record<string, unknown>[] : [];
  const health = Array.isArray(lifecycle.health) ? lifecycle.health as Record<string, unknown>[] : [];

  return <div className="fixed inset-0 z-[85] flex items-center justify-center bg-black/45 p-5">
    <div role="dialog" aria-modal="true" className="flex max-h-[88vh] w-full max-w-5xl flex-col rounded-md bg-surface shadow-xl">
      <header className="flex h-14 items-center justify-between border-b border-border px-5"><h2 className="font-semibold">浏览器模板管理</h2><button type="button" onClick={onClose} aria-label="关闭"><X className="h-4 w-4" /></button></header>
      <div className="grid min-h-0 flex-1 grid-cols-[280px_minmax(0,1fr)]">
        <aside className="overflow-auto border-r border-border p-3">{loading ? <Loader2 className="m-3 h-4 w-4 animate-spin" /> : templates.map((template) => <button key={`${template.template_key}-${template.version}`} type="button" onClick={() => setSelected(template)} className={`mb-1 w-full rounded-md px-3 py-2 text-left ${selected?.template_key === template.template_key ? 'bg-blue-50 text-blue-700' : 'hover:bg-surface-secondary'}`}><div className="text-sm font-medium">{template.display_name}</div><div className="mt-1 text-xs opacity-70">v{template.version} · {template.platform_name || template.platform_code}</div></button>)}</aside>
        <main className="overflow-auto p-5">{error && <div className="mb-4 flex gap-2 text-sm text-red-600"><AlertCircle className="h-4 w-4" />{error}</div>}{selected && <>
          <div className="flex items-start justify-between gap-4"><div><h3 className="text-lg font-semibold">{selected.display_name}</h3><p className="mt-1 text-sm text-text-secondary">{selected.description || selected.template_key}</p></div><button type="button" onClick={() => onRegenerate(selected)} className="inline-flex h-9 items-center gap-2 rounded-md bg-blue-600 px-3 text-sm font-medium text-white"><RefreshCw className="h-4 w-4" />重新生成模板</button></div>
          <section className="mt-6"><h4 className="text-sm font-semibold">版本健康</h4><div className="mt-2 overflow-hidden rounded-md border border-border">{health.length ? health.map((item) => <div key={String(item.template_version)} className="grid grid-cols-4 border-b border-border px-3 py-2 text-sm last:border-b-0"><span>v{String(item.template_version)}</span><span>{String(item.status || 'healthy')}</span><span>运行 {String(item.total_runs || 0)}</span><span>页面失败 {String(item.page_changed_failures || 0)}</span></div>) : <div className="p-3 text-sm text-text-tertiary">暂无运行健康数据</div>}</div></section>
          <section className="mt-6"><h4 className="text-sm font-semibold">升级与回滚</h4><div className="mt-2 space-y-2">{batches.length ? batches.map((item) => <div key={String(item.id)} className="flex items-center justify-between rounded-md border border-border px-3 py-2 text-sm"><span>{String(item.operation)} · v{String(item.from_version)} → v{String(item.to_version)} · {String(item.status)}</span>{item.operation === 'upgrade' && item.status !== 'running' && <button type="button" disabled={busy === String(item.id)} onClick={async () => { if (!confirm('确认将该批次涉及的全部任务回滚到旧版本？')) return; setBusy(String(item.id)); try { await rollbackBrowserTemplateBatch(authToken, selected.template_key, String(item.id)); setLifecycle(await getBrowserTemplateLifecycle(authToken, selected.template_key)); } catch (reason) { setError(reason instanceof Error ? reason.message : '回滚失败'); } finally { setBusy(''); } }} className="inline-flex items-center gap-1 text-red-600"><RotateCcw className="h-3.5 w-3.5" />回滚</button>}</div>) : <div className="text-sm text-text-tertiary">暂无升级批次</div>}</div></section>
        </>}</main>
      </div>
    </div>
  </div>;
}
