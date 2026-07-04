interface PoolLike {
  query(sql: string, params?: unknown[]): Promise<unknown>;
}

export async function ensureCompanyContextSecret(
  pool: PoolLike,
  secret: string,
): Promise<void> {
  await pool.query(
    `
    INSERT INTO enterprise_ai_private.context_secret (id, secret, updated_at)
    VALUES (true, $1, CURRENT_TIMESTAMP)
    ON CONFLICT (id) DO UPDATE
    SET secret = EXCLUDED.secret,
        updated_at = CURRENT_TIMESTAMP
    `,
    [secret],
  );
}
