/**
 * JSON Schemas for request validation. Fastify (Ajv) checks these before any handler runs, so
 * handlers only ever see well-formed input. Ajv is configured strictly in app.js: no type
 * coercion ("5" is not a number, "true" is not a boolean) and unknown fields are rejected.
 */

const latitude = { type: 'number', minimum: -90, maximum: 90 };
const longitude = { type: 'number', minimum: -180, maximum: 180 };

export const orderSchema = {
  type: 'object',
  additionalProperties: false,
  required: ['order_id', 'pickup_lat', 'pickup_lon', 'drop_lat', 'drop_lon', 'weight_kg', 'volume_m3',
    'temp_controlled', 'hazmat', 'priority'],
  properties: {
    order_id: { type: 'string', minLength: 1, maxLength: 64, pattern: '^[A-Za-z0-9_-]+$' },
    customer: { type: 'string', maxLength: 200 },
    pickup_lat: latitude,
    pickup_lon: longitude,
    drop_lat: latitude,
    drop_lon: longitude,
    weight_kg: { type: 'number', exclusiveMinimum: 0 },
    volume_m3: { type: 'number', exclusiveMinimum: 0 },
    temp_controlled: { type: 'boolean' },
    hazmat: { type: 'boolean' },
    priority: { type: 'string', enum: ['express', 'standard'] },
  },
};

export const MAX_BATCH = 100;

export const batchSchema = {
  type: 'object',
  additionalProperties: false,
  required: ['orders'],
  properties: { orders: { type: 'array', minItems: 1, maxItems: MAX_BATCH, items: orderSchema } },
};

export const availableQuery = {
  type: 'object',
  additionalProperties: false,
  properties: { available: { type: 'string', enum: ['true', 'false'] } },
};

export const assignmentQuery = {
  type: 'object',
  additionalProperties: false,
  properties: { status: { type: 'string', enum: ['assigned', 'completed', 'cancelled'] } },
};

export const orderIdParams = {
  type: 'object',
  required: ['order_id'],
  properties: { order_id: { type: 'string', minLength: 1, maxLength: 64 } },
};
