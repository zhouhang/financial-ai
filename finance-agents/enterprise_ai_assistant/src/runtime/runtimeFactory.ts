import type { AppConfig } from '../config.js';
import { ClaudeAgentRuntime } from './claudeAgentRuntime.js';
import { createMockRuntime } from './mockRuntime.js';
import type { AgentRuntime } from './types.js';

export function createRuntime(config: AppConfig): AgentRuntime {
  if (config.runtime === 'mock') {
    return createMockRuntime();
  }
  return new ClaudeAgentRuntime(config);
}
