const SAFE_VALUE = /^[A-Za-z0-9_.:-]{1,128}$/;

function safeValue(value: unknown): string | undefined {
  if ((typeof value !== "string" && typeof value !== "number") || typeof value === "boolean") return undefined;
  const candidate = String(value);
  return SAFE_VALUE.test(candidate) ? candidate : undefined;
}

export class GatewayError extends Error {
  readonly statusCode: number | undefined;
  readonly code: string | undefined;
  readonly requestId: string | undefined;
  readonly retryAfter: number | undefined;
  readonly indeterminate: boolean;
  readonly rpcCode: number | undefined;

  constructor(message: string, options: {
    statusCode?: number | undefined;
    code?: unknown;
    requestId?: unknown;
    retryAfter?: number | undefined;
    indeterminate?: boolean;
    rpcCode?: number | undefined;
  } = {}) {
    super(message);
    this.name = new.target.name;
    this.statusCode = options.statusCode;
    this.code = safeValue(options.code);
    this.requestId = safeValue(options.requestId);
    this.retryAfter = options.retryAfter;
    this.indeterminate = options.indeterminate ?? false;
    this.rpcCode = options.rpcCode;
  }
}

export class AuthenticationError extends GatewayError {}
export class ForbiddenError extends GatewayError {}
export class PolicyDeniedError extends ForbiddenError {}
export class NotFoundError extends GatewayError {}
export class ConflictError extends GatewayError {}
export class ValidationError extends GatewayError {}
export class RateLimitError extends GatewayError {}
export class ServerError extends GatewayError {}
export class ProtocolError extends GatewayError {}
export class UnsupportedCapabilityError extends GatewayError {}
export class TransportError extends GatewayError {}
export class GatewayTimeoutError extends TransportError {}
export class IndeterminateOutcomeError extends TransportError {
  constructor(message: string, requestId?: string) {
    super(message, { requestId, indeterminate: true });
  }
}
export class UnexpectedRedirectError extends TransportError {}
export class MCPRemoteError extends GatewayError {}

export function errorForHttpResponse(
  statusCode: number,
  body: unknown,
  requestId: string | undefined,
  retryAfter: number | undefined,
): GatewayError {
  const error = typeof body === "object" && body !== null && "error" in body
    ? (body as { error?: unknown }).error
    : undefined;
  const code = typeof error === "object" && error !== null && "code" in error
    ? (error as { code?: unknown }).code
    : undefined;
  const options = { statusCode, code, requestId, retryAfter };
  if (safeValue(code) === "policy_blocked") return new PolicyDeniedError("Gateway policy denied the request", options);
  if (statusCode === 401) return new AuthenticationError("Gateway authentication failed", options);
  if (statusCode === 403) return new ForbiddenError("Gateway authorization denied the request", options);
  if (statusCode === 404) return new NotFoundError("Gateway resource was not found", options);
  if (statusCode === 409) return new ConflictError("Gateway request conflicted with current state", options);
  if (statusCode === 400 || statusCode === 422) return new ValidationError("Gateway rejected the request", options);
  if (statusCode === 429) return new RateLimitError("Gateway rate limit was reached", options);
  if (statusCode >= 500) return new ServerError("Gateway server error", options);
  return new GatewayError("Gateway returned an unsuccessful response", options);
}
