import { AuthenticationError } from "./errors.js";
import type { TokenProvider } from "./config.js";

export function resolveToken(provider: TokenProvider): string {
  let token: unknown;
  try {
    token = provider();
  } catch {
    throw new AuthenticationError("Credential provider failed");
  }
  if (typeof token !== "string" || token.length === 0 || token.trim() !== token) {
    throw new AuthenticationError("Credential provider returned no valid token");
  }
  if ([...token].some((char) => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127)) {
    throw new AuthenticationError("Credential provider returned an invalid token");
  }
  return token;
}
