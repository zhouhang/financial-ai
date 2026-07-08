import type { NextFunction, Request, Response } from 'express';
import jwt from 'jsonwebtoken';

import type { AuthenticatedUser } from './types.js';

declare global {
  namespace Express {
    interface Request {
      user?: AuthenticatedUser;
    }
  }
}

export type AuthErrorCode = 'missing_token' | 'invalid_token' | 'missing_company';

export class AuthError extends Error {
  constructor(public readonly code: AuthErrorCode) {
    super(code);
    this.name = 'AuthError';
  }
}

export function authenticateBearerToken(
  authorizationHeader: string | undefined,
  jwtSecret: string,
): AuthenticatedUser {
  const token = extractBearerToken(authorizationHeader);
  if (!token) {
    throw new AuthError('missing_token');
  }

  let decoded: string | jwt.JwtPayload;
  try {
    decoded = jwt.verify(token, jwtSecret, { algorithms: ['HS256'] });
  } catch (_error) {
    throw new AuthError('invalid_token');
  }

  if (!decoded || typeof decoded === 'string') {
    throw new AuthError('invalid_token');
  }

  const companyId = asString(decoded.company_id);
  if (!companyId) {
    throw new AuthError('missing_company');
  }

  return {
    userId: asString(decoded.sub) || asString(decoded.user_id) || '',
    companyId,
    role: asString(decoded.role) || undefined,
    raw: { ...decoded },
  };
}

export function requireAuth(jwtSecret: string) {
  return (req: Request, res: Response, next: NextFunction): void => {
    try {
      req.user = authenticateBearerToken(req.header('authorization'), jwtSecret);
      next();
    } catch (_error) {
      res.status(401).json({
        success: false,
        error: '请先登录后再使用企业 AI 助手',
      });
    }
  };
}

export function extractBearerToken(header: string | undefined): string {
  const normalized = (header || '').trim();
  if (!normalized) {
    return '';
  }
  const [scheme, token] = normalized.split(/\s+/, 2);
  if (!scheme || scheme.toLowerCase() !== 'bearer' || !token) {
    return '';
  }
  return token.trim();
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}
