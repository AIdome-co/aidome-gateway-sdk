export interface ReasoningMetadata {
  readonly requested?: string;
  readonly applied?: string;
  readonly clamped?: boolean;
}

export interface GatewayMetadata {
  readonly reasoning?: ReasoningMetadata;
  readonly requestId?: string;
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return undefined;
  return value as Record<string, unknown>;
}

function getHeader(headers: Headers | Record<string, string> | undefined, name: string): string | undefined {
  if (!headers) return undefined;
  if (headers instanceof Headers) return headers.get(name) ?? undefined;
  const match = Object.entries(headers).find(([key]) => key.toLowerCase() === name.toLowerCase());
  return match?.[1];
}

export function extractGatewayMetadata(body?: unknown, headers?: Headers | Record<string, string>): GatewayMetadata {
  const top = asRecord(body);
  const reasoning = asRecord(asRecord(top?.aidome)?.reasoning);
  const requested = typeof reasoning?.requested === "string"
    ? reasoning.requested
    : getHeader(headers, "X-AIdome-Reasoning-Requested");
  const applied = typeof reasoning?.applied === "string"
    ? reasoning.applied
    : getHeader(headers, "X-AIdome-Reasoning-Applied");
  const clampedHeader = getHeader(headers, "X-AIdome-Reasoning-Clamped")?.toLowerCase();
  const clamped = typeof reasoning?.clamped === "boolean"
    ? reasoning.clamped
    : clampedHeader === "true" ? true : clampedHeader === "false" ? false : undefined;
  const requestID = getHeader(headers, "X-AIdome-Request-Id") ?? getHeader(headers, "X-Request-ID");
  const metadata: GatewayMetadata = {
    ...(requested !== undefined || applied !== undefined || clamped !== undefined
      ? { reasoning: { ...(requested !== undefined ? { requested } : {}), ...(applied !== undefined ? { applied } : {}), ...(clamped !== undefined ? { clamped } : {}) } }
      : {}),
    ...(requestID !== undefined
      ? { requestId: requestID }
      : {}),
  };
  return Object.freeze(metadata);
}

/** Inspect one provider stream event while leaving stream ownership with the caller. */
export function extractStreamMetadata(chunk: unknown): GatewayMetadata {
  return extractGatewayMetadata(chunk);
}
