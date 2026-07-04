import { describe, expect, it } from 'vitest';

import { ENTERPRISE_AI_SYSTEM_PROMPT } from '../src/prompts/systemPrompt.js';

describe('ENTERPRISE_AI_SYSTEM_PROMPT', () => {
  it('states the current-company SQL-backed answer contract', () => {
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('只能分析当前登录企业的数据');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('关键财务数字必须来自已执行的 SQL 或脚本结果');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('tools/query.mjs');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('缺失数据');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('最终回答前不要输出中间推理或英文过程说明');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('不要只说明结果已保存到文件');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('不要提及内部数据表名');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('默认使用入账口径');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('只有用户明确要求按下单时间时');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('不要继续做订单级明细归因');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('过程：');
    expect(ENTERPRISE_AI_SYSTEM_PROMPT).toContain('最终答案：');
  });
});
