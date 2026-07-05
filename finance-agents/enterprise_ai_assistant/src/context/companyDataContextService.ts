import { renderCompanyDataContextMarkdown } from './companyDataContextRenderer.js';
import type { CompanyDataContextPackRepository } from './companyDataContextPackRepository.js';
import type {
  CompanyDataContextPack,
  CompanyDataContextResolved,
} from './companyDataContextTypes.js';

export interface CompanyDataContextServiceDeps {
  repository: CompanyDataContextPackRepository;
  buildPack(companyId: string, options: { includeStats: boolean }): Promise<CompanyDataContextPack>;
  ttlMs?: number;
  refreshBackoffMs?: number;
  maxRefreshBackoffMs?: number;
}

export class CompanyDataContextService {
  private readonly ttlMs: number;
  private readonly refreshBackoffMs: number;
  private readonly maxRefreshBackoffMs: number;
  private readonly refreshes = new Set<string>();
  private readonly failedRefreshUntil = new Map<string, number>();
  private readonly refreshFailureStreak = new Map<string, number>();

  constructor(private readonly deps: CompanyDataContextServiceDeps) {
    this.ttlMs = deps.ttlMs ?? 24 * 60 * 60 * 1000;
    this.refreshBackoffMs = deps.refreshBackoffMs ?? 10 * 60 * 1000;
    // Cap the exponential backoff so a permanently-broken cache (e.g. missing
    // migration 050) stops re-running the expensive stats refresh every 10min
    // and settles to at most once every few hours until the deploy is fixed.
    this.maxRefreshBackoffMs = deps.maxRefreshBackoffMs ?? 6 * 60 * 60 * 1000;
  }

  async resolve(companyId: string): Promise<CompanyDataContextResolved> {
    const { cached, errorMessage: cacheErrorMessage } = await this.safeGetPack(companyId);
    if (cached && cached.status === 'ready' && cached.pack && !isExpired(cached.expiresAt)) {
      return { pack: cached.pack, markdown: cached.markdown, source: 'cache', stale: false };
    }

    if (cached?.pack && cached.markdown) {
      this.enqueueRefresh(companyId);
      return { pack: cached.pack, markdown: cached.markdown, source: 'cache', stale: true };
    }

    try {
      const pack = await this.deps.buildPack(companyId, { includeStats: false });
      const markdown = renderCompanyDataContextMarkdown(pack);
      const upsertErrorMessage = await this.safeUpsertPack({
        companyId,
        pack,
        markdown,
        expiresAt: new Date(Date.now() + this.ttlMs).toISOString(),
      });
      this.enqueueRefresh(companyId);
      return {
        pack,
        markdown,
        source: 'generated',
        stale: false,
        errorMessage: cacheErrorMessage || upsertErrorMessage,
      };
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      await this.safeMarkFailed({ companyId, errorMessage: message });
      return {
        pack: null,
        markdown:
          '公司数据上下文暂不可用。请优先通过只读数据目录做有限探索，并在最终答案中说明数据上下文未刷新成功。',
        source: 'fallback',
        stale: true,
        errorMessage: message,
      };
    }
  }

  private enqueueRefresh(companyId: string): void {
    if (this.refreshes.has(companyId)) return;
    if ((this.failedRefreshUntil.get(companyId) || 0) > Date.now()) return;
    this.refreshes.add(companyId);
    void this.refresh(companyId).finally(() => this.refreshes.delete(companyId));
  }

  private async refresh(companyId: string): Promise<void> {
    try {
      const pack = await this.deps.buildPack(companyId, { includeStats: true });
      const upsertErrorMessage = await this.safeUpsertPack({
        companyId,
        pack,
        markdown: renderCompanyDataContextMarkdown(pack),
        expiresAt: new Date(Date.now() + this.ttlMs).toISOString(),
      });
      if (upsertErrorMessage) {
        this.scheduleFailureBackoff(companyId);
        await this.safeMarkFailed({ companyId, errorMessage: upsertErrorMessage });
        return;
      }
      this.clearFailureBackoff(companyId);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      this.scheduleFailureBackoff(companyId);
      await this.safeMarkFailed({ companyId, errorMessage: message });
    }
  }

  // Exponential backoff on persistent refresh failure: each consecutive failure
  // doubles the wait (base refreshBackoffMs) up to maxRefreshBackoffMs, so a
  // doomed 17s stats scan is retried ever less often instead of every 10min
  // forever. A successful refresh clears the streak.
  private scheduleFailureBackoff(companyId: string): void {
    const streak = (this.refreshFailureStreak.get(companyId) || 0) + 1;
    this.refreshFailureStreak.set(companyId, streak);
    const backoff = Math.min(
      this.refreshBackoffMs * 2 ** (streak - 1),
      this.maxRefreshBackoffMs,
    );
    this.failedRefreshUntil.set(companyId, Date.now() + backoff);
  }

  private clearFailureBackoff(companyId: string): void {
    this.refreshFailureStreak.delete(companyId);
    this.failedRefreshUntil.delete(companyId);
  }

  private async safeGetPack(companyId: string) {
    try {
      return { cached: await this.deps.repository.getPack(companyId), errorMessage: undefined };
    } catch (error) {
      return {
        cached: null,
        errorMessage: error instanceof Error ? error.message : String(error),
      };
    }
  }

  private async safeUpsertPack(input: {
    companyId: string;
    pack: CompanyDataContextPack;
    markdown: string;
    expiresAt: string;
  }): Promise<string | undefined> {
    try {
      await this.deps.repository.upsertPack(input);
      return undefined;
    } catch (error) {
      return error instanceof Error ? error.message : String(error);
    }
  }

  private async safeMarkFailed(input: {
    companyId: string;
    errorMessage: string;
  }): Promise<void> {
    try {
      await this.deps.repository.markFailed(input);
    } catch {
      // Cache write failure must not block chat startup.
    }
  }
}

function isExpired(expiresAt: string | null | undefined): boolean {
  if (!expiresAt) return false;
  const timestamp = Date.parse(expiresAt);
  return Number.isFinite(timestamp) && timestamp <= Date.now();
}
