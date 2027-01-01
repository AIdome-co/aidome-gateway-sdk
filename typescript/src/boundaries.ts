import { ProtocolError, ValidationError } from "./errors.js";

function rejectTraversal(path: string): void {
  if (path.split("/").some((part) => part === "." || part === "..")) {
    throw new ValidationError("Gateway base URL path must not contain traversal segments");
  }
}

/**
 * Return the normalized base URL without trailing slashes.
 * `checkTransport` receives the parsed URL and throws if its scheme or host is not allowed.
 */
export function parseBaseURL(value: string, checkTransport: (url: URL) => void): string {
  const raw = value.trim();
  if (!raw) throw new ValidationError("A Gateway base URL is required");
  const rawPath = raw.match(/^[A-Za-z][A-Za-z\d+.-]*:\/\/[^/?#]*(\/[^?#]*)?/)?.[1] ?? "";
  let decodedRawPath: string;
  try {
    decodedRawPath = decodeURIComponent(rawPath);
  } catch {
    throw new ValidationError("Gateway base URL path encoding is invalid");
  }
  rejectTraversal(decodedRawPath);
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new ValidationError("Gateway base URL is invalid");
  }
  if ((url.protocol !== "http:" && url.protocol !== "https:") || !url.hostname) {
    throw new ValidationError("Gateway base URL must be an absolute HTTP(S) URL");
  }
  if (url.username || url.password) throw new ValidationError("Gateway base URL must not include credentials");
  if (url.search || url.hash) throw new ValidationError("Gateway base URL must not include a query or fragment");
  checkTransport(url);
  rejectTraversal(decodeURIComponent(url.pathname));
  url.pathname = url.pathname.replace(/\/+$/, "");
  return url.toString().replace(/\/$/, "");
}

/** Decode one JSON document, or return `undefined` for empty text. Throws if it is not JSON. */
export function decodeJSON(content: string): unknown {
  return content ? JSON.parse(content) as unknown : undefined;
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
