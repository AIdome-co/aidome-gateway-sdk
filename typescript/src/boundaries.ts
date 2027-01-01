import { ProtocolError, ValidationError } from "./errors.js";

function hasControlCharacter(value: string): boolean {
  return [...value].some((character) => character < " " || character === "\x7f");
}

/** A host needs labels of 1 to 63 characters. One trailing dot is allowed. */
function hasInvalidLabel(hostname: string): boolean {
  if (hostname.startsWith("[")) return false;
  return hostname.replace(/\.$/, "").split(".").some((label) => label.length < 1 || label.length > 63);
}

/** Refuse unreadable escapes, and backslashes or traversal however often they are encoded. */
function checkPath(path: string): void {
  let decoded: string;
  try {
    decoded = decodeURIComponent(path);
  } catch {
    throw new ValidationError("Gateway base URL path encoding is invalid");
  }
  let previous = path;
  while (true) {
    if (decoded.includes("\\")) throw new ValidationError("Gateway base URL must not contain backslashes");
    if (decoded.split("/").some((part) => part === "." || part === "..")) {
      throw new ValidationError("Gateway base URL path must not contain traversal segments");
    }
    if (decoded === previous) return;
    previous = decoded;
    decoded = decoded.replace(/%[0-7][0-9A-Fa-f]/g, (escape) => String.fromCharCode(parseInt(escape.slice(1), 16)));
  }
}

/**
 * Return the normalized base URL without trailing slashes.
 * `checkTransport` receives the parsed URL and throws if its scheme or host is not allowed.
 */
export function parseBaseURL(value: string, checkTransport: (url: URL) => void): string {
  const raw = value.trim();
  if (!raw) throw new ValidationError("A Gateway base URL is required");
  // Check the text itself: new URL() silently repairs all of these.
  if (hasControlCharacter(raw)) throw new ValidationError("Gateway base URL must not contain control characters");
  if (raw.includes("\\")) throw new ValidationError("Gateway base URL must not contain backslashes");
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new ValidationError("Gateway base URL is invalid");
  }
  const [, authority, path] = /^https?:\/\/([^/?#]+)([^?#]*)/i.exec(raw) ?? [];
  if (authority === undefined || path === undefined) {
    throw new ValidationError("Gateway base URL must be an absolute HTTP(S) URL");
  }
  if (authority.includes("@")) throw new ValidationError("Gateway base URL must not include credentials");
  if (hasInvalidLabel(url.hostname)) throw new ValidationError("Gateway base URL is invalid");
  if (url.search || url.hash) throw new ValidationError("Gateway base URL must not include a query or fragment");
  checkTransport(url);
  checkPath(path);
  url.pathname = url.pathname.replace(/\/+$/, "");
  // An empty "?" or "#" would otherwise stay in the text and swallow appended path segments.
  url.search = "";
  url.hash = "";
  return url.toString().replace(/\/$/, "");
}

/** Decode one JSON document, or return `undefined` for empty content. Throws if it is not JSON in UTF-8. */
export function decodeJSON(content: string | Uint8Array): unknown {
  const text = typeof content === "string" ? content : new TextDecoder("utf-8", { fatal: true }).decode(content);
  return text ? JSON.parse(text) as unknown : undefined;
}

function tooLarge(): ProtocolError {
  return new ProtocolError("Gateway response exceeded the configured size limit", { code: "response_too_large" });
}

/** Refuse a response whose Content-Length is already over the limit. */
export function checkDeclaredLength(contentLength: string | null, maxBytes: number): void {
  if (contentLength && Number(contentLength) > maxBytes) throw tooLarge();
}

/** Pass a body through until its total size passes `maxBytes`. `onDone` runs once, when reading ends. */
export function limitStream(body: ReadableStream<Uint8Array>, maxBytes: number, onDone: () => void): ReadableStream<Uint8Array> {
  const reader = body.getReader();
  let total = 0;
  let released = false;
  const release = (): void => {
    if (!released) {
      released = true;
      onDone();
    }
  };
  return new ReadableStream<Uint8Array>({
    async pull(controller) {
      try {
        const next = await reader.read();
        if (next.done) {
          release();
          controller.close();
          return;
        }
        total += next.value.byteLength;
        if (total > maxBytes) {
          await reader.cancel();
          release();
          controller.error(tooLarge());
          return;
        }
        controller.enqueue(next.value);
      } catch (error) {
        release();
        controller.error(error);
      }
    },
    async cancel(reason) {
      await reader.cancel(reason);
      release();
    },
  });
}
