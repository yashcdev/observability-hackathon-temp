'use strict';

const express = require('express');
const { Pool } = require('pg');
// @opentelemetry/api exposes the logs API that NodeSDK registers (the separate
// @opentelemetry/api-logs package uses a different global and stays no-op).
const { trace, metrics, logs, SeverityNumber, SpanStatusCode } = require('@opentelemetry/api');

const SERVICE_NAME = process.env.OTEL_SERVICE_NAME || 'inventory-api';
const SERVICE_VERSION = process.env.SERVICE_VERSION || '1.0.0';
const ADMIN_TOKEN = process.env.ADMIN_TOKEN || '';
const PORT = Number(process.env.PORT || 3000);
const BASELINE_ERROR_RATE = Number(process.env.INVENTORY_DB_ERROR_RATE || 0.002);
const BASELINE_DB_DELAY_MS = Number(process.env.INVENTORY_DB_DELAY_MS || 0);

const tracer = trace.getTracer('inventory_api');
const meter = metrics.getMeter('inventory_api');
const logger = logs.getLogger('inventory-api');
const reservations = meter.createCounter('inventory.reservations', {
  description: 'Inventory reservations processed, split by result',
  unit: '{reservation}',
});

const pool = new Pool({
  host: process.env.PGHOST || 'postgres',
  port: Number(process.env.PGPORT || 5432),
  user: process.env.PGUSER || 'inventory',
  password: process.env.PGPASSWORD || 'inventory',
  database: process.env.PGDATABASE || 'inventory',
  max: 8,
  idleTimeoutMillis: 10_000,
  connectionTimeoutMillis: 2_500,
});

const baselineFault = {
  db_delay_ms: BASELINE_DB_DELAY_MS,
  error_rate: BASELINE_ERROR_RATE,
  expires_at: null,
};
let fault = { ...baselineFault };

function effectiveFault() {
  if (fault.expires_at !== null && Date.now() >= fault.expires_at) {
    fault = { ...baselineFault };
  }
  return fault;
}

function logEvent(level, message, attrs = {}) {
  const severityNumber =
    level === 'ERROR' ? SeverityNumber.ERROR : level === 'WARN' ? SeverityNumber.WARN : SeverityNumber.INFO;
  logger.emit({
    severityNumber,
    severityText: level,
    body: message,
    attributes: attrs,
  });
  // Mirror a concise line to stdout for `docker compose logs`.
  const ts = new Date().toISOString();
  console.log(`${ts} ${level} inventory-api ${message} ${Object.keys(attrs).length ? JSON.stringify(attrs) : ''}`.trim());
}

function requireAdmin(req, res, next) {
  if (ADMIN_TOKEN && req.get('x-admin-token') !== ADMIN_TOKEN) {
    return res.status(401).json({ error: 'invalid admin token' });
  }
  return next();
}

async function withDbSpan(name, fn, attrs = {}) {
  return tracer.startActiveSpan(name, async (span) => {
    for (const [key, value] of Object.entries(attrs)) span.setAttribute(key, value);
    try {
      return await fn(span);
    } catch (error) {
      span.recordException(error);
      span.setStatus({ code: SpanStatusCode.ERROR, message: error.message });
      throw error;
    } finally {
      span.end();
    }
  });
}

async function initDb() {
  let lastError;
  for (let attempt = 1; attempt <= 20; attempt += 1) {
    try {
      await pool.query(`
        CREATE TABLE IF NOT EXISTS inventory (
          product_id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          quantity INTEGER NOT NULL CHECK (quantity >= 0),
          reserved INTEGER NOT NULL DEFAULT 0
        )
      `);
      await pool.query(`
        INSERT INTO inventory (product_id, name, quantity, reserved) VALUES
          (1, 'AWS Hoodie', 500, 0),
          (2, 'Kubernetes Mug', 800, 0),
          (3, 'Grafana Sticker Pack', 1200, 0),
          (4, 'Observability Notebook', 600, 0)
        ON CONFLICT (product_id) DO NOTHING
      `);
      logEvent('INFO', 'database schema ready');
      return;
    } catch (error) {
      lastError = error;
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }
  throw lastError;
}

async function maybeInjectDelay() {
  const current = effectiveFault();
  if (current.db_delay_ms > 0) {
    await withDbSpan('inventory.db.delay', (span) => {
      span.setAttribute('inventory.fault', 'db_delay');
      return pool.query('SELECT pg_sleep($1)', [current.db_delay_ms / 1000]);
    });
  }
}

async function reserveInventory(orderId, productId, quantity) {
  await maybeInjectDelay();
  const current = effectiveFault();
  if (current.error_rate > 0 && Math.random() < current.error_rate) {
    throw new Error('simulated database deadlock: could not serialize access due to concurrent update');
  }

  const client = await pool.connect();
  try {
    await client.query('BEGIN');
    const updated = await client.query(
      `UPDATE inventory
          SET quantity = quantity - $2, reserved = reserved + $2
        WHERE product_id = $1 AND quantity >= $2
        RETURNING product_id, name, quantity, reserved`,
      [productId, quantity],
    );
    if (updated.rowCount === 0) {
      await client.query('ROLLBACK');
      return null;
    }
    await client.query('COMMIT');
    return updated.rows[0];
  } catch (error) {
    try {
      await client.query('ROLLBACK');
    } catch (_) {
      // connection may already be aborted; the original error is more useful
    }
    throw error;
  } finally {
    client.release();
  }
}

const app = express();
app.disable('x-powered-by');
app.use(express.json({ limit: '32kb' }));

app.get('/', (_req, res) => {
  res.json({
    service: SERVICE_NAME,
    version: SERVICE_VERSION,
    endpoints: ['/health', '/ready', '/api/inventory', '/api/reserve', '/api/slow'],
  });
});

app.get('/health', (_req, res) => {
  res.json({ status: 'ok', service: SERVICE_NAME, version: SERVICE_VERSION });
});

app.get('/ready', async (_req, res) => {
  try {
    await pool.query('SELECT 1');
    res.json({ status: 'ready' });
  } catch (error) {
    res.status(503).json({ status: 'not-ready', detail: error.message });
  }
});

app.get('/api/inventory', async (_req, res) => {
  try {
    await maybeInjectDelay();
    const result = await pool.query(
      'SELECT product_id, name, quantity, reserved FROM inventory ORDER BY product_id',
    );
    res.json({ items: result.rows });
  } catch (error) {
    logEvent('ERROR', `inventory listing failed: ${error.message}`);
    res.status(503).json({ error: 'inventory unavailable' });
  }
});

app.post('/api/reserve', async (req, res) => {
  const productId = Number(req.body?.product_id);
  const quantity = Number(req.body?.quantity || 1);
  const orderId = typeof req.body?.order_id === 'string' ? req.body.order_id.slice(0, 64) : 'unknown';

  if (!Number.isInteger(productId) || productId < 1) {
    return res.status(400).json({ error: 'product_id must be a positive integer' });
  }
  if (!Number.isInteger(quantity) || quantity < 1 || quantity > 10) {
    return res.status(400).json({ error: 'quantity must be an integer between 1 and 10' });
  }

  return withDbSpan(
    'inventory.reserve',
    async () => {
      try {
        const item = await reserveInventory(orderId, productId, quantity);
        if (!item) {
          reservations.add(1, { result: 'out_of_stock' });
          logEvent('WARN', `reservation rejected: out of stock order_id=${orderId} product_id=${productId}`);
          return res.status(409).json({ error: 'out of stock', order_id: orderId });
        }
        reservations.add(1, { result: 'success' });
        logEvent('INFO', `reservation confirmed order_id=${orderId} product_id=${productId} quantity=${quantity}`);
        return res.json({ status: 'reserved', order_id: orderId, item });
      } catch (error) {
        reservations.add(1, { result: 'failed' });
        logEvent('ERROR', `inventory reservation failed: ${error.message} order_id=${orderId} product_id=${productId}`);
        return res.status(503).json({ error: 'inventory reservation failed' });
      }
    },
    { 'inventory.order_id': orderId, 'inventory.product_id': productId },
  );
});

app.get('/api/slow', async (_req, res) => {
  try {
    await withDbSpan('inventory.slow_report', () => pool.query('SELECT pg_sleep(0.8)'));
    logEvent('WARN', 'slow inventory report generated');
    res.json({ status: 'done' });
  } catch (error) {
    logEvent('ERROR', `slow report failed: ${error.message}`);
    res.status(503).json({ error: 'report failed' });
  }
});

app.get('/admin/fault', requireAdmin, (_req, res) => {
  const current = effectiveFault();
  res.json({
    ...current,
    remaining_seconds: current.expires_at ? Math.max(0, Math.round((current.expires_at - Date.now()) / 1000)) : null,
  });
});

app.post('/admin/fault', requireAdmin, (req, res) => {
  const body = req.body || {};
  if (body.reset) {
    fault = { ...baselineFault };
    logEvent('INFO', 'fault profile reset to baseline');
    return res.json({ ...fault, remaining_seconds: null });
  }
  const duration = Math.min(3600, Math.max(5, Number(body.duration_seconds || 120)));
  const next = { ...baselineFault, expires_at: Date.now() + duration * 1000 };
  if (body.db_delay_ms !== undefined) next.db_delay_ms = Math.min(10_000, Math.max(0, Number(body.db_delay_ms)));
  if (body.error_rate !== undefined) next.error_rate = Math.min(1, Math.max(0, Number(body.error_rate)));
  fault = next;
  logEvent('WARN', `fault profile injected db_delay_ms=${next.db_delay_ms} error_rate=${next.error_rate}`);
  return res.json({ ...fault, remaining_seconds: duration });
});

app.post('/admin/fault/reset', requireAdmin, (_req, res) => {
  fault = { ...baselineFault };
  logEvent('INFO', 'fault profile reset to baseline');
  res.json({ ...fault, remaining_seconds: null });
});

app.use((err, _req, res, _next) => {
  logEvent('ERROR', `unhandled request error: ${err.message}`);
  res.status(500).json({ error: 'internal error' });
});

let server;
async function start() {
  await initDb();
  server = app.listen(PORT, '0.0.0.0', () => {
    logEvent('INFO', `inventory-api listening on :${PORT}`);
  });
}

async function stop(signal) {
  logEvent('INFO', `inventory-api stopping (${signal})`);
  if (server) {
    await new Promise((resolve) => server.close(resolve));
  }
  await pool.end().catch(() => {});
  process.exit(0);
}

process.on('SIGTERM', () => stop('SIGTERM'));
process.on('SIGINT', () => stop('SIGINT'));

start().catch((error) => {
  logEvent('ERROR', `inventory-api failed to start: ${error.message}`);
  console.error(error);
  process.exit(1);
});
