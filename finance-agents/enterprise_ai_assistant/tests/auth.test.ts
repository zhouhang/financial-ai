import express from 'express';
import jwt from 'jsonwebtoken';
import request from 'supertest';
import { describe, expect, it } from 'vitest';

import { authenticateBearerToken, requireAuth } from '../src/auth.js';

describe('authenticateBearerToken', () => {
  it('extracts subject and company id from a valid HS256 token', () => {
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1', role: 'admin' }, 'secret');

    const user = authenticateBearerToken(`Bearer ${token}`, 'secret');

    expect(user).toMatchObject({
      userId: 'user-1',
      companyId: 'company-1',
      role: 'admin',
    });
    expect(user.raw.sub).toBe('user-1');
  });

  it('throws missing_company when company_id is absent', () => {
    const token = jwt.sign({ sub: 'user-1' }, 'secret');

    expect(() => authenticateBearerToken(`Bearer ${token}`, 'secret')).toThrow(/missing_company/);
  });
});

describe('requireAuth', () => {
  it('returns HTTP 401 for invalid token', async () => {
    const app = express();
    app.get('/private', requireAuth('secret'), (_req, res) => res.json({ success: true }));

    const response = await request(app)
      .get('/private')
      .set('authorization', 'Bearer definitely-not-valid');

    expect(response.status).toBe(401);
    expect(response.body).toEqual({
      success: false,
      error: '请先登录后再使用企业 AI 助手',
    });
  });

  it('returns HTTP 401 when company_id is missing', async () => {
    const token = jwt.sign({ sub: 'user-1' }, 'secret');
    const app = express();
    app.get('/private', requireAuth('secret'), (_req, res) => res.json({ success: true }));

    const response = await request(app).get('/private').set('authorization', `Bearer ${token}`);

    expect(response.status).toBe(401);
    expect(response.body).toEqual({
      success: false,
      error: '请先登录后再使用企业 AI 助手',
    });
  });
});
