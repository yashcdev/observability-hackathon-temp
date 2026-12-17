'use strict';

// Loaded with `node --require ./instrumentation.cjs server.cjs` so every
// instrumented module (http, express, pg) is patched before the app imports it.

const { metrics } = require('@opentelemetry/api');
const { NodeSDK } = require('@opentelemetry/sdk-node');
const { resourceFromAttributes } = require('@opentelemetry/resources');
const { HostMetrics } = require('@opentelemetry/host-metrics');
const { RuntimeNodeInstrumentation } = require('@opentelemetry/instrumentation-runtime-node');
const { BatchSpanProcessor } = require('@opentelemetry/sdk-trace');
const { PeriodicExportingMetricReader } = require('@opentelemetry/sdk-metrics');
const { BatchLogRecordProcessor } = require('@opentelemetry/sdk-logs');
const { OTLPTraceExporter } = require('@opentelemetry/exporter-trace-otlp-proto');
const { OTLPMetricExporter } = require('@opentelemetry/exporter-metrics-otlp-proto');
const { OTLPLogExporter } = require('@opentelemetry/exporter-logs-otlp-proto');
const { HttpInstrumentation } = require('@opentelemetry/instrumentation-http');
const { ExpressInstrumentation } = require('@opentelemetry/instrumentation-express');
const { PgInstrumentation } = require('@opentelemetry/instrumentation-pg');

const baseEndpoint = (process.env.OTEL_EXPORTER_OTLP_ENDPOINT || 'http://otel-collector:4318').replace(/\/+$/, '');

const resource = resourceFromAttributes({
  'service.name': process.env.OTEL_SERVICE_NAME || 'inventory-api',
  'service.version': process.env.SERVICE_VERSION || '1.0.0',
  'deployment.environment.name': process.env.DEPLOYMENT_ENVIRONMENT || 'local',
});

const traceExporter = new OTLPTraceExporter({ url: `${baseEndpoint}/v1/traces` });
const metricExporter = new OTLPMetricExporter({ url: `${baseEndpoint}/v1/metrics` });
const logExporter = new OTLPLogExporter({ url: `${baseEndpoint}/v1/logs` });

const sdk = new NodeSDK({
  resource,
  // OTel JS 3.x processors take an options object: { exporter, ... }.
  spanProcessors: [new BatchSpanProcessor({ exporter: traceExporter, scheduledDelayMillis: 1000, maxExportBatchSize: 512 })],
  metricReaders: [
    new PeriodicExportingMetricReader({
      exporter: metricExporter,
      exportIntervalMillis: 10000,
      exportTimeoutMillis: 8000,
    }),
  ],
  logRecordProcessors: [
    new BatchLogRecordProcessor({ exporter: logExporter, scheduledDelayMillis: 1000, maxExportBatchSize: 512 }),
  ],
  instrumentations: [
    new HttpInstrumentation({
      ignoreIncomingRequestHook: (req) => req.url === '/health' || req.url === '/ready',
    }),
    new ExpressInstrumentation(),
    // Node/V8 runtime metrics: nodejs.eventloop.*, v8js.memory.heap.*, v8js.gc.*
    new RuntimeNodeInstrumentation(),
    // Do not capture SQL parameter values (order ids, quantities) in spans.
    new PgInstrumentation({ enhancedDatabaseReporting: false }),
  ],
});

sdk.start();

// Process-level CPU/memory metrics (process.cpu.*, process.memory.*) via the
// SDK's registered global meter provider. Fail-soft: telemetry must never stop the app.
let hostMetrics;
try {
  hostMetrics = new HostMetrics({ meterProvider: metrics.getMeterProvider(), name: 'inventory-api-runtime' });
  hostMetrics.start();
} catch (error) {
  console.error('host-metrics instrumentation failed to start', error);
}
console.log(`inventory-api OTel SDK started (OTLP HTTP -> ${baseEndpoint})`);

let shuttingDown = false;
async function shutdown(signal) {
  if (shuttingDown) return;
  shuttingDown = true;
  console.log(`inventory-api received ${signal}, flushing telemetry`);
  try {
    if (hostMetrics && typeof hostMetrics.stop === 'function') hostMetrics.stop();
    await sdk.shutdown();
  } catch (error) {
    console.error('OTel SDK shutdown failed', error);
  } finally {
    process.exit(0);
  }
}

process.on('SIGTERM', () => shutdown('SIGTERM'));
process.on('SIGINT', () => shutdown('SIGINT'));

module.exports = { sdk };
