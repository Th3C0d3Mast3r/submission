/** An error with an HTTP status and a stable machine-readable code. */
export class ApiError extends Error {
  constructor(statusCode, code, message, details = undefined) {
    super(message);
    this.statusCode = statusCode;
    this.code = code;
    this.details = details;
  }
}

export const notFound = (what) => new ApiError(404, 'not_found', `${what} not found`);
export const conflict = (code, message, details) => new ApiError(409, code, message, details);
export const badRequest = (code, message, details) => new ApiError(400, code, message, details);

/** Turn Fastify/Ajv validation output into `[{ field, message }]`. */
function validationDetails(error) {
  return error.validation.map((v) => {
    const base = v.instancePath.replace(/^\//, '').replaceAll('/', '.');
    const field = v.params?.missingProperty
      ? [base, v.params.missingProperty].filter(Boolean).join('.')
      : v.params?.additionalProperty
        ? [base, v.params.additionalProperty].filter(Boolean).join('.')
        : base || '(body)';
    const message = v.params?.additionalProperty ? 'is not an allowed field' : v.message;
    return { field, message };
  });
}

/** Every error leaves the API in one shape: { error: { code, message, details? } }. */
export function errorHandler(error, request, reply) {
  if (error instanceof ApiError) {
    return reply.status(error.statusCode).send({ error: { code: error.code, message: error.message, details: error.details } });
  }
  if (error.validation) {
    return reply.status(400).send({
      error: { code: 'invalid_request', message: `Invalid ${error.validationContext ?? 'request'}`, details: validationDetails(error) },
    });
  }
  if (error.statusCode && error.statusCode < 500) {
    // e.g. malformed JSON, empty body, unsupported content type
    return reply.status(error.statusCode).send({ error: { code: 'bad_request', message: error.message } });
  }
  request.log.error(error);
  return reply.status(500).send({ error: { code: 'internal_error', message: 'Unexpected server error' } });
}
