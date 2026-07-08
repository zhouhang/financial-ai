import type { CapabilityContext, EnterpriseCapability, SelectedCapability } from './types.js';

export function selectCapability(input: {
  capabilities: EnterpriseCapability[];
  question: string;
  now: Date;
}): SelectedCapability | null {
  const context: CapabilityContext = {
    question: input.question,
    now: input.now,
  };

  let selected: SelectedCapability | null = null;
  for (const capability of input.capabilities) {
    const match = capability.classify(context);
    if (!match.matched || match.confidence <= 0) {
      continue;
    }
    if (!selected || match.confidence > selected.match.confidence) {
      selected = { capability, match };
    }
  }
  return selected;
}
