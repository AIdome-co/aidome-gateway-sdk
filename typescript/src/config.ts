import { ValidationError } from "./errors.js";

export type TokenProvider = () => string;
export type VerifyTLS = "system";

export interface RetryPolicyOptions {
  maxAttempts?: number;
  baseDelaySeconds?: number;
  maxDelaySeconds?: number;
}

export class RetryPolicy {
  readonly maxAttempts: number;
  readonly baseDelaySeconds: number;
  readonly maxDelaySeconds: number;

  constructor(options: RetryPolicyOptions = {}) {
    this.maxAttempts = options.maxAttempts ?? 1;
    this.baseDelaySeconds = options.baseDelaySeconds ?? 0.2;
    this.maxDelaySeconds = options.maxDelaySeconds ?? 2;
    if (!Number.isInteger(this.maxAttempts) || this.maxAttempts < 1 || this.maxAttempts > 5) {
      throw new ValidationError("Retry attempts must be between 1 and 5");
    }
    if (!Number.isFinite(this.baseDelaySeconds) || !Number.isFinite(this.maxDelaySeconds)
      || this.baseDelaySeconds < 0 || this.maxDelaySeconds < 0 || this.baseDelaySeconds > this.maxDelaySeconds) {
      throw new ValidationError("Retry delays must be non-negative and base cannot exceed maximum");
    }
    Object.freeze(this);
  }
}

export interface GatewayConfigOptions {
  baseURL: string;
  tokenProvider: TokenProvider;
  timeoutMs?: number;
  maxResponseBytes?: number;
  maxConcurrency?: number;
  allowInsecureLoopback?: boolean;
  verifyTLS?: VerifyTLS;
  retryPolicy?: RetryPolicy;
  fetch?: typeof globalThis.fetch;
}

export type MCPConfigOptions = GatewayConfigOptions;

function isLoopback(hostname: string): boolean {
  const host = hostname.toLowerCase().replace(/^\[|\]$/g, "");
  return host === "localhost" || host === "127.0.0.1" || host === "::1";
}

function validateOptions(options: GatewayConfigOptions, inference: boolean): string {
  if (typeof options.tokenProvider !== "function") throw new ValidationError("A token provider callback is required");
  const raw = options.baseURL.trim();
  if (!raw) throw new ValidationError("A Gateway base URL is required");
  const rawPath = raw.match(/^[A-Za-z][A-Za-z\d+.-]*:\/\/[^/?#]*(\/[^?#]*)?/)?.[1] ?? "";
  let decodedRawPath: string;
  try {
    decodedRawPath = decodeURIComponent(rawPath);
  } catch {
    throw new ValidationError("Gateway base URL path encoding is invalid");
  }
  if (decodedRawPath.split("/").some((part) => part === "." || part === "..")) {
    throw new ValidationError("Gateway base URL path must not contain traversal segments");
  }
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new ValidationError("Gateway base URL is invalid");
  }
  if (!new Set(["http:", "https:"]).has(url.protocol) || !url.hostname) {
    throw new ValidationError("Gateway base URL must be an absolute HTTP(S) URL");
  }
  if (url.username || url.password) throw new ValidationError("Gateway base URL must not include credentials");
  if (url.search || url.hash) throw new ValidationError("Gateway base URL must not include a query or fragment");
  if (options.allowInsecureLoopback !== undefined && typeof options.allowInsecureLoopback !== "boolean") {
    throw new ValidationError("Loopback HTTP option must be a boolean");
  }
  if (options.verifyTLS !== undefined && options.verifyTLS !== "system") {
    throw new ValidationError("TLS verification option is invalid");
  }
  if (options.retryPolicy !== undefined && !(options.retryPolicy instanceof RetryPolicy)) {
    throw new ValidationError("retryPolicy must be a RetryPolicy");
  }
  if (options.fetch !== undefined && typeof options.fetch !== "function") {
    throw new ValidationError("fetch must be a function");
  }
  const loopbackAllowed = options.allowInsecureLoopback === true && isLoopback(url.hostname);
  if (url.protocol === "http:" && !loopbackAllowed) {
    throw new ValidationError("HTTP is permitted only for explicitly enabled loopback fixtures");
  }
  const decodedPath = decodeURIComponent(url.pathname);
  if (decodedPath.split("/").some((part) => part === "." || part === "..")) {
    throw new ValidationError("Gateway base URL path must not contain traversal segments");
  }
  if (inference) {
    const path = url.pathname.replace(/\/+$/, "");
    if (path.endsWith("/v1/v1")) throw new ValidationError("Inference base URL must contain exactly one /v1 suffix");
    if (!path.endsWith("/v1")) throw new ValidationError("Inference base URL must end in /v1");
  }
  url.pathname = url.pathname.replace(/\/+$/, "");
  return url.toString().replace(/\/$/, "");
}

export class GatewayConfig {
  readonly baseURL: string;
  readonly tokenProvider: TokenProvider;
  readonly timeoutMs: number;
  readonly maxResponseBytes: number;
  readonly maxConcurrency: number;
  readonly allowInsecureLoopback: boolean;
  readonly verifyTLS: VerifyTLS;
  readonly retryPolicy: RetryPolicy;
  readonly fetch: typeof globalThis.fetch | undefined;

  constructor(options: GatewayConfigOptions) {
    this.baseURL = validateOptions(options, true);
    this.tokenProvider = options.tokenProvider;
    this.timeoutMs = options.timeoutMs ?? 30_000;
    this.maxResponseBytes = options.maxResponseBytes ?? 16 * 1024 * 1024;
    this.maxConcurrency = options.maxConcurrency ?? 32;
    this.allowInsecureLoopback = options.allowInsecureLoopback ?? false;
    this.verifyTLS = options.verifyTLS ?? "system";
    this.retryPolicy = options.retryPolicy ?? new RetryPolicy();
    this.fetch = options.fetch;
    validateLimits(this.timeoutMs, this.maxResponseBytes, this.maxConcurrency);
    Object.freeze(this);
  }
}

export class MCPConfig {
  readonly baseURL: string;
  readonly tokenProvider: TokenProvider;
  readonly timeoutMs: number;
  readonly maxResponseBytes: number;
  readonly maxConcurrency: number;
  readonly allowInsecureLoopback: boolean;
  readonly verifyTLS: VerifyTLS;
  readonly retryPolicy: RetryPolicy;
  readonly fetch: typeof globalThis.fetch | undefined;

  constructor(options: MCPConfigOptions) {
    this.baseURL = validateOptions(options, false);
    this.tokenProvider = options.tokenProvider;
    this.timeoutMs = options.timeoutMs ?? 30_000;
    this.maxResponseBytes = options.maxResponseBytes ?? 16 * 1024 * 1024;
    this.maxConcurrency = options.maxConcurrency ?? 32;
    this.allowInsecureLoopback = options.allowInsecureLoopback ?? false;
    this.verifyTLS = options.verifyTLS ?? "system";
    this.retryPolicy = options.retryPolicy ?? new RetryPolicy();
    this.fetch = options.fetch;
    validateLimits(this.timeoutMs, this.maxResponseBytes, this.maxConcurrency);
    Object.freeze(this);
  }
}

function validateLimits(timeoutMs: number, maxResponseBytes: number, maxConcurrency: number): void {
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) throw new ValidationError("Timeout must be greater than zero");
  if (!Number.isInteger(maxResponseBytes) || maxResponseBytes <= 0) {
    throw new ValidationError("Maximum response size must be greater than zero");
  }
  if (!Number.isInteger(maxConcurrency) || maxConcurrency < 1 || maxConcurrency > 256) {
    throw new ValidationError("Maximum concurrency must be between 1 and 256");
  }
}
