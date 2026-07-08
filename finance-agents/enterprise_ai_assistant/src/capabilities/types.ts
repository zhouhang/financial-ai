export interface CapabilityMatch<TMetadata extends Record<string, unknown> = Record<string, unknown>> {
  matched: boolean;
  confidence: number;
  reason?: string;
  metadata?: TMetadata;
}

export interface CapabilityContext {
  question: string;
  now: Date;
}

export interface CapabilityPromptContext<
  TMatch extends CapabilityMatch = CapabilityMatch,
> extends CapabilityContext {
  match: TMatch;
  session?: {
    id: string;
    runId: string;
    companyId: string;
    userId: string;
    internalUrl?: string;
  };
}

export interface EnterpriseCapability<
  TMatch extends CapabilityMatch = CapabilityMatch,
> {
  key: string;
  classify(context: CapabilityContext): TMatch;
  buildPrompt(context: CapabilityPromptContext<TMatch>): string;
}

export interface SelectedCapability<
  TCapability extends EnterpriseCapability = EnterpriseCapability,
> {
  capability: TCapability;
  match: ReturnType<TCapability['classify']>;
}
