// Runtime configuration. Everything that can differ between deployments, and
// every secret, is read from the environment here and nowhere else.
//
//   SHELF_DATA_DIR        where the JSON files live            (default ./data)
//   SHELF_UPLOADS_DIR     avatars and covers                   (default <data>/uploads)
//   SHELF_PORT            HTTP port for `shelf serve`          (default 8080)
//   SHELF_TIMEZONE        IANA zone the library runs in        (default UTC)
//   SHELF_TOKEN_PEPPER    secret mixed into stored token hashes (required in production)
//   SHELF_LOG_LEVEL       debug | info | warn | error          (default info)
//   NODE_ENV              "production" enables strict checks
import path from 'node:path';

const DEFAULTS = Object.freeze({
  port: 8080,
  timezone: 'UTC',
  loanDays: 14,
  maxLoans: 5,
  finePerDayCents: 25,
  blockBalanceCents: 500,
  holdPickupDays: 3,
  tokenTtlDays: 30,
  maxBodyBytes: 2 * 1024 * 1024,
  logLevel: 'info',
});

function int(value, fallback, name) {
  if (value === undefined || value === '') return fallback;
  const n = Number(value);
  if (!Number.isInteger(n) || n < 0) {
    throw new Error(`config: ${name} must be a non-negative integer`);
  }
  return n;
}

function validTimezone(tz) {
  try {
    new Intl.DateTimeFormat('en-CA', { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

/**
 * Build the config object. `overrides` wins over the environment and is what
 * tests use; it may contain any key of the returned object.
 */
export function loadConfig(env = process.env, overrides = {}) {
  const dataDir = path.resolve(overrides.dataDir ?? env.SHELF_DATA_DIR ?? './data');
  const config = {
    env: env.NODE_ENV ?? 'development',
    dataDir,
    uploadsDir: path.resolve(overrides.uploadsDir ?? env.SHELF_UPLOADS_DIR ?? path.join(dataDir, 'uploads')),
    port: int(env.SHELF_PORT, DEFAULTS.port, 'SHELF_PORT'),
    timezone: env.SHELF_TIMEZONE || DEFAULTS.timezone,
    loanDays: DEFAULTS.loanDays,
    maxLoans: DEFAULTS.maxLoans,
    finePerDayCents: DEFAULTS.finePerDayCents,
    blockBalanceCents: DEFAULTS.blockBalanceCents,
    holdPickupDays: DEFAULTS.holdPickupDays,
    tokenTtlDays: int(env.SHELF_TOKEN_TTL_DAYS, DEFAULTS.tokenTtlDays, 'SHELF_TOKEN_TTL_DAYS'),
    tokenPepper: env.SHELF_TOKEN_PEPPER ?? '',
    maxBodyBytes: DEFAULTS.maxBodyBytes,
    logLevel: env.SHELF_LOG_LEVEL || DEFAULTS.logLevel,
  };
  Object.assign(config, overrides);

  if (!validTimezone(config.timezone)) {
    throw new Error(`config: unknown timezone ${config.timezone}`);
  }
  if (config.env === 'production' && !config.tokenPepper) {
    throw new Error('config: SHELF_TOKEN_PEPPER must be set in production');
  }
  return Object.freeze(config);
}
