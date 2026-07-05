import pg from 'pg';
import type { PoolConfig } from 'pg';

export interface DatabaseConfig {
  database: PoolConfig;
  persistenceDatabase?: PoolConfig;
}

export interface PoolTuning {
  max?: number;
}

function withTuning(base: PoolConfig, tuning?: PoolTuning): PoolConfig {
  if (tuning?.max === undefined) {
    return base;
  }
  return { ...base, max: tuning.max };
}

export function createPool(config: DatabaseConfig, tuning?: PoolTuning): pg.Pool {
  return new pg.Pool(withTuning(config.database, tuning));
}

export function createPersistencePool(config: DatabaseConfig, tuning?: PoolTuning): pg.Pool {
  return new pg.Pool(withTuning(config.persistenceDatabase ?? config.database, tuning));
}
