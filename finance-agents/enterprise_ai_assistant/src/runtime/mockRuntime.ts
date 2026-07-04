import type { AgentRuntime, RuntimeEvent, RuntimeRequest } from './types.js';

export interface MockRuntimeOptions {
  fail?: boolean;
  answer?: string;
}

export function createMockRuntime(options: MockRuntimeOptions = {}): AgentRuntime {
  return new MockRuntime(options);
}

export class MockRuntime implements AgentRuntime {
  constructor(private readonly options: MockRuntimeOptions = {}) {}

  async *run(_request: RuntimeRequest): AsyncIterable<RuntimeEvent> {
    yield { type: 'raw', raw: { type: 'prompt_accepted' } };
    yield { type: 'raw', raw: { type: 'thinking', text: 'plan' } };
    yield { type: 'raw', raw: { type: 'tool_use', name: 'query' } };
    yield { type: 'raw', raw: { type: 'file_write', path: 'scripts/analysis.py' } };
    yield { type: 'raw', raw: { type: 'bash', command: 'python scripts/analysis.py' } };
    yield { type: 'raw', raw: { type: 'assistant_delta', text: 'final answer starts' } };

    if (this.options.fail) {
      yield {
        type: 'error',
        error: {
          code: 'mock_runtime_failed',
          message: 'Mock runtime failed',
        },
      };
      return;
    }

    yield { type: 'assistant_delta', text: this.options.answer || '这是一个模拟企业 AI 助手回答。' };
    yield { type: 'done', providerSessionId: 'mock-provider-session' };
  }
}
