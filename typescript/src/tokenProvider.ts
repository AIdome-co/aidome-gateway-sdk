import { execFileSync } from "node:child_process";
import { AuthenticationError } from "./errors.js";
import type { TokenProvider } from "./config.js";

/**
 * Options for {@link aidomeTokenProvider}.
 *
 * `server` is the AIdome server URL; leave it out to use `AIDOME_SERVER`, which the
 * helper reads itself. `extraArgs` are passed through, for example `["--device-code"]`.
 * `timeoutMs` bounds one run of the helper, sign-in included.
 */
export interface AidomeTokenProviderOptions {
  server?: string;
  command?: string | readonly string[];
  extraArgs?: readonly string[];
  refreshMarginSeconds?: number;
  timeoutMs?: number;
}

/**
 * A token provider that signs in with the `aidome-token` helper and caches the token.
 *
 * The first call runs `aidome-token --format json`, which signs in through the
 * organization's identity provider and prints the token with its lifetime. Later calls
 * return the cached token until it is `refreshMarginSeconds` from expiry, then run the
 * helper again; the helper refreshes silently from its own cache. Token values never
 * appear in errors.
 */
export function aidomeTokenProvider(options: AidomeTokenProviderOptions = {}): TokenProvider {
  const { server, command = "aidome-token", extraArgs = [], refreshMarginSeconds = 60, timeoutMs = 300_000 } = options;
  if (server !== undefined && (typeof server !== "string" || server.trim() === "")) {
    throw new TypeError("server must be a non-empty URL or undefined");
  }
  if (!(refreshMarginSeconds >= 0)) {
    throw new RangeError("refreshMarginSeconds must not be negative");
  }
  if (!(timeoutMs > 0)) {
    throw new RangeError("timeoutMs must be positive");
  }
  const base = typeof command === "string" ? [command] : [...command];
  const [file, ...prefix] = base;
  if (file === undefined || !base.every((part) => typeof part === "string" && part !== "")) {
    throw new TypeError("command must name the aidome-token executable");
  }
  const args = [...prefix, "--format", "json", ...(server === undefined ? [] : [`--server=${server}`]), ...extraArgs];

  let cached: { token: string; expiresAt: number } | undefined;

  const run = (): { token: string; expiresAt: number } => {
    let stdout: string;
    try {
      stdout = execFileSync(file, args, { encoding: "utf8", stdio: ["inherit", "pipe", "inherit"], timeout: timeoutMs, maxBuffer: 1024 * 1024 });
    } catch (error) {
      const failure = error as { code?: unknown; status?: unknown; signal?: unknown };
      if (failure.code === "ENOENT") {
        throw new AuthenticationError("aidome-token was not found; install it or pass command");
      }
      if (failure.code === "ETIMEDOUT") {
        throw new AuthenticationError("aidome-token did not finish signing in in time");
      }
      if (typeof failure.status === "number") {
        throw new AuthenticationError(`aidome-token failed with exit code ${failure.status}; see its output above`);
      }
      throw new AuthenticationError("aidome-token could not be started");
    }
    let payload: unknown;
    try {
      payload = JSON.parse(stdout);
    } catch {
      throw new AuthenticationError("aidome-token printed output that is not JSON");
    }
    if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
      throw new AuthenticationError("aidome-token printed output that is not a token");
    }
    const { access_token: token, expires_in: expiresIn } = payload as Record<string, unknown>;
    if (typeof token !== "string" || token === "") {
      throw new AuthenticationError("aidome-token printed no access token");
    }
    if (typeof expiresIn !== "number" || !Number.isFinite(expiresIn)) {
      throw new AuthenticationError("aidome-token printed no token lifetime");
    }
    return { token, expiresAt: Date.now() + Math.max(0, expiresIn) * 1000 };
  };

  return () => {
    if (cached !== undefined && Date.now() < cached.expiresAt - refreshMarginSeconds * 1000) {
      return cached.token;
    }
    cached = undefined;
    cached = run();
    return cached.token;
  };
}
