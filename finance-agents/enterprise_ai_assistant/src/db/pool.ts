import pg from 'pg';
import type { PoolConfig } from 'pg';

export interface DatabaseConfig {
  database: PoolConfig;
  persistenceDatabase?: PoolConfig;
}

export function createPool(config: DatabaseConfig): pg.Pool {
  return new pg.Pool(config.database);
}

export function createPersistencePool(config: DatabaseConfig): pg.Pool {
  return new pg.Pool(config.persistenceDatabase ?? config.database);
}
