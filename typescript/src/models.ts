import { ProtocolError, ValidationError } from "./errors.js";

const SENSITIVE_EXTRA_KEY = /token|secret|credential|password|authorization|api.?key|private.?key|cookie/i;
const MODEL_ID_MAX = 512;

export interface ModelInfo {
  readonly id: string;
  readonly object: "model";
  readonly created?: number;
  readonly ownedBy?: string;
  readonly extra: Readonly<Record<string, string | number | boolean | null>>;
}

export interface ModelList {
  readonly object: "list";
  readonly data: readonly ModelInfo[];
}

export function validateModelID(modelID: string): string {
  if (typeof modelID !== "string" || !modelID || modelID.length > MODEL_ID_MAX) {
    throw new ValidationError("Model ID must be a non-empty string of at most 512 characters");
  }
  if ([...modelID].some((char) => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127)) {
    throw new ValidationError("Model ID contains a control character");
  }
  if (modelID.split("/").some((segment) => segment === "." || segment === "..")) {
    throw new ValidationError("Model ID cannot be a URL traversal segment");
  }
  return modelID;
}

function parseModelItem(value: unknown): ModelInfo {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ProtocolError("Gateway model item was not an object", { code: "invalid_model" });
  }
  const item = value as Record<string, unknown>;
  if (typeof item.id !== "string" || !item.id || item.id.length > MODEL_ID_MAX) {
    throw new ProtocolError("Gateway model item is missing a valid ID", { code: "invalid_model" });
  }
  try {
    validateModelID(item.id);
  } catch {
    throw new ProtocolError("Gateway returned an invalid model ID", { code: "invalid_model" });
  }
  if (item.object !== undefined && item.object !== "model") {
    throw new ProtocolError("Gateway returned an unknown model object type", { code: "unknown_model_type" });
  }
  if (item.created !== undefined && (typeof item.created !== "number" || !Number.isSafeInteger(item.created))) {
    throw new ProtocolError("Gateway returned an invalid model timestamp", { code: "invalid_model" });
  }
  if (item.owned_by !== undefined && typeof item.owned_by !== "string") {
    throw new ProtocolError("Gateway returned an invalid model owner", { code: "invalid_model" });
  }
  const extra: Record<string, string | number | boolean | null> = {};
  for (const [key, entry] of Object.entries(item)) {
    if (["id", "object", "created", "owned_by"].includes(key) || SENSITIVE_EXTRA_KEY.test(key)) continue;
    if (entry === null || typeof entry === "boolean" || typeof entry === "number" || typeof entry === "string" && entry.length <= 256) {
      extra[key] = entry;
    }
  }
  return {
    id: item.id,
    object: "model",
    ...(typeof item.created === "number" ? { created: item.created } : {}),
    ...(typeof item.owned_by === "string" ? { ownedBy: item.owned_by } : {}),
    extra: Object.freeze(extra),
  };
}

export function parseModelList(value: unknown): ModelList {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ProtocolError("Gateway model list had an unexpected shape", { code: "invalid_model_list" });
  }
  const list = value as Record<string, unknown>;
  if (list.object !== "list" || !Array.isArray(list.data)) {
    throw new ProtocolError("Gateway model list omitted its data array", { code: "invalid_model_list" });
  }
  return Object.freeze({ object: "list" as const, data: Object.freeze(list.data.map(parseModelItem)) });
}

export function parseModel(value: unknown): ModelInfo {
  return Object.freeze(parseModelItem(value));
}
