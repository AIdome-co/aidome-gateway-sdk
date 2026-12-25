import { ProtocolError, ValidationError } from "./errors.js";

const SENSITIVE_EXTRA_KEY = /token|secret|credential|password|authorization|api.?key|private.?key|cookie|provider.?config/i;
const MODEL_ID_MAX = 512;
export type ModelJSON = null | boolean | number | string | readonly ModelJSON[] | { readonly [key: string]: ModelJSON };

export interface ModelPricing {
  readonly input?: number;
  readonly output?: number;
  readonly prompt?: string;
  readonly completion?: string;
  readonly inputCostPer1k?: number;
  readonly outputCostPer1k?: number;
  readonly raw: Readonly<Record<string, ModelJSON>>;
}

export interface ModelInfo {
  readonly id: string;
  readonly object: "model";
  readonly created?: number;
  readonly ownedBy?: string;
  readonly pricing?: ModelPricing;
  readonly supportedParameters?: readonly string[];
  /** Limits and input types, when the gateway states them. Absent means unknown. */
  readonly contextLength?: number;
  readonly maxInputTokens?: number;
  readonly maxOutputTokens?: number;
  readonly inputModalities?: readonly string[];
  readonly outputModalities?: readonly string[];
  readonly extra: Readonly<Record<string, ModelJSON>>;
}

export interface ModelList {
  readonly object: "list";
  readonly data: readonly ModelInfo[];
}

export interface ModelInfoDetails {
  readonly mode?: string;
  readonly maxInputTokens?: number;
  readonly maxOutputTokens?: number;
  readonly maxTokens?: number;
  readonly supportsVision?: boolean;
  readonly supportsPdfInput?: boolean;
  readonly supportsReasoning?: boolean;
  readonly supportsFunctionCalling?: boolean;
  readonly inputCostPerToken?: number;
  readonly outputCostPerToken?: number;
  readonly extra: Readonly<Record<string, ModelJSON>>;
}

export interface ModelCatalogEntry {
  readonly modelName: string;
  readonly modelInfo: ModelInfoDetails;
}

export interface ModelCatalog { readonly data: readonly ModelCatalogEntry[]; }

export function parseModelInfo(value: unknown): ModelCatalog {
  if (typeof value !== "object" || value === null || Array.isArray(value) || !Array.isArray((value as { data?: unknown }).data)) {
    throw new ProtocolError("Gateway model info response had an unexpected shape", { code: "invalid_model_info" });
  }
  const data = (value as { data: unknown[] }).data;
  const allowed = new Set(["mode", "max_input_tokens", "max_output_tokens", "max_tokens", "supports_vision", "supports_pdf_input", "supports_reasoning", "supports_function_calling", "input_cost_per_token", "output_cost_per_token"]);
  const entries = data.map((row): ModelCatalogEntry => {
    if (typeof row !== "object" || row === null || Array.isArray(row)) throw new ProtocolError("Gateway model info response contained an invalid row", { code: "invalid_model_info" });
    const item = row as Record<string, unknown>;
    if (typeof item.model_name !== "string" || typeof item.model_info !== "object" || item.model_info === null || Array.isArray(item.model_info)) {
      throw new ProtocolError("Gateway model info response contained an invalid row", { code: "invalid_model_info" });
    }
    const info = item.model_info as Record<string, unknown>;
    if (info.mode !== undefined && typeof info.mode !== "string") throw new ProtocolError("Gateway model info contained an invalid mode", { code: "invalid_model_info" });
    const numeric = new Map([["max_input_tokens", "maxInputTokens"], ["max_output_tokens", "maxOutputTokens"], ["max_tokens", "maxTokens"], ["input_cost_per_token", "inputCostPerToken"], ["output_cost_per_token", "outputCostPerToken"]]);
    for (const key of numeric.keys()) if (info[key] !== undefined && (typeof info[key] !== "number" || !Number.isFinite(info[key]) || (info[key] as number) < 0)) throw new ProtocolError("Gateway model info contained an invalid number", { code: "invalid_model_info" });
    const booleans = new Map([["supports_vision", "supportsVision"], ["supports_pdf_input", "supportsPdfInput"], ["supports_reasoning", "supportsReasoning"], ["supports_function_calling", "supportsFunctionCalling"]]);
    for (const key of booleans.keys()) if (info[key] !== undefined && typeof info[key] !== "boolean") throw new ProtocolError("Gateway model info contained an invalid capability", { code: "invalid_model_info" });
    const details: Record<string, unknown> = { extra: safeJSON(Object.fromEntries(Object.entries(info).filter(([key]) => !allowed.has(key)))) };
    if (typeof info.mode === "string") details.mode = info.mode;
    for (const [key, target] of numeric) if (typeof info[key] === "number") details[target] = info[key];
    for (const [key, target] of booleans) if (typeof info[key] === "boolean") details[target] = info[key];
    return Object.freeze({ modelName: item.model_name, modelInfo: Object.freeze(details) as unknown as ModelInfoDetails });
  });
  return Object.freeze({ data: Object.freeze(entries) });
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

function safeJSON(value: unknown, depth = 0): ModelJSON {
  if (depth > 8) return null;
  if (value === null || typeof value === "boolean") return value;
  if (typeof value === "string") return value.slice(0, 4096);
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (Array.isArray(value)) return value.slice(0, 256).map((entry) => safeJSON(entry, depth + 1));
  if (typeof value === "object") {
    return Object.fromEntries(Object.entries(value).slice(0, 256)
      .filter(([key]) => !SENSITIVE_EXTRA_KEY.test(key))
      .map(([key, entry]) => [key, safeJSON(entry, depth + 1)]));
  }
  return null;
}

function numberField(value: unknown, field: string): number | undefined {
  if (value === undefined || value === null) return undefined;
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    throw new ProtocolError(`Gateway returned invalid model ${field}`, { code: "invalid_model" });
  }
  return value;
}

function positiveInteger(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 ? value : undefined;
}

function stringArray(value: unknown): readonly string[] | undefined {
  return Array.isArray(value) && value.every((entry) => typeof entry === "string")
    ? Object.freeze([...value] as string[]) : undefined;
}

function limitFields(item: Record<string, unknown>): Partial<ModelInfo> {
  const architecture = typeof item.architecture === "object" && item.architecture !== null
    ? item.architecture as Record<string, unknown> : {};
  const fields = {
    contextLength: positiveInteger(item.context_length),
    maxInputTokens: positiveInteger(item.max_input_tokens),
    maxOutputTokens: positiveInteger(item.max_output_tokens),
    inputModalities: stringArray(architecture.input_modalities),
    outputModalities: stringArray(architecture.output_modalities),
  };
  return Object.fromEntries(Object.entries(fields).filter(([, field]) => field !== undefined)) as Partial<ModelInfo>;
}

function parseModelItem(value: unknown): ModelInfo {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ProtocolError("Gateway model item was not an object", { code: "invalid_model" });
  }
  const item = value as Record<string, unknown>;
  if (typeof item.id !== "string" || !item.id || item.id.length > MODEL_ID_MAX) {
    throw new ProtocolError("Gateway model item is missing a valid ID", { code: "invalid_model" });
  }
  try { validateModelID(item.id); } catch {
    throw new ProtocolError("Gateway returned an invalid model ID", { code: "invalid_model" });
  }
  if (item.object !== undefined && item.object !== "model") {
    throw new ProtocolError("Gateway returned an unknown model object type", { code: "unknown_model_type" });
  }
  if (item.created !== undefined && item.created !== null && (!Number.isInteger(item.created) || typeof item.created !== "number")) {
    throw new ProtocolError("Gateway returned an invalid model timestamp", { code: "invalid_model" });
  }
  if (item.owned_by !== undefined && item.owned_by !== null && typeof item.owned_by !== "string") {
    throw new ProtocolError("Gateway returned an invalid model owner", { code: "invalid_model" });
  }
  const priceValue = item.pricing ?? (("input_cost_per_1k" in item || "output_cost_per_1k" in item)
    ? { input_cost_per_1k: item.input_cost_per_1k, output_cost_per_1k: item.output_cost_per_1k } : undefined);
  let pricing: ModelPricing | undefined;
  if (priceValue !== undefined && priceValue !== null) {
    if (typeof priceValue !== "object" || Array.isArray(priceValue)) {
      throw new ProtocolError("Gateway returned invalid model pricing", { code: "invalid_model" });
    }
    const p = priceValue as Record<string, unknown>;
    if ((p.prompt !== undefined && typeof p.prompt !== "string") || (p.completion !== undefined && typeof p.completion !== "string")) {
      throw new ProtocolError("Gateway returned invalid per-token pricing", { code: "invalid_model" });
    }
    const input = numberField(p.input, "pricing");
    const output = numberField(p.output, "pricing");
    const inputCostPer1k = numberField(p.input_cost_per_1k, "pricing");
    const outputCostPer1k = numberField(p.output_cost_per_1k, "pricing");
    pricing = Object.freeze({
      ...(input === undefined ? {} : { input }),
      ...(output === undefined ? {} : { output }),
      ...(inputCostPer1k === undefined ? {} : { inputCostPer1k }),
      ...(outputCostPer1k === undefined ? {} : { outputCostPer1k }),
      ...(typeof p.prompt === "string" ? { prompt: p.prompt } : {}),
      ...(typeof p.completion === "string" ? { completion: p.completion } : {}),
      raw: safeJSON(p) as Readonly<Record<string, ModelJSON>>,
    });
  }
  if (item.supported_parameters !== undefined && item.supported_parameters !== null &&
    (!Array.isArray(item.supported_parameters) || !item.supported_parameters.every((p) => typeof p === "string"))) {
    throw new ProtocolError("Gateway returned invalid supported parameters", { code: "invalid_model" });
  }
  const known = new Set(["id", "object", "created", "owned_by", "pricing", "supported_parameters", "input_cost_per_1k", "output_cost_per_1k"]);
  const extra = safeJSON(Object.fromEntries(Object.entries(item).filter(([key]) => !known.has(key) && !SENSITIVE_EXTRA_KEY.test(key)))) as Readonly<Record<string, ModelJSON>>;
  return Object.freeze({
    id: item.id, object: "model", ...(typeof item.created === "number" ? { created: item.created } : {}),
    ...(typeof item.owned_by === "string" ? { ownedBy: item.owned_by } : {}), ...(pricing ? { pricing } : {}),
    ...(Array.isArray(item.supported_parameters) ? { supportedParameters: Object.freeze([...item.supported_parameters] as string[]) } : {}),
    ...limitFields(item),
    extra,
  });
}

export function parseModelList(value: unknown): ModelList {
  if (typeof value !== "object" || value === null || Array.isArray(value) || (value as { object?: unknown }).object !== "list") {
    throw new ProtocolError("Gateway model list had an unexpected shape", { code: "invalid_model_list" });
  }
  const data = (value as { data?: unknown }).data;
  if (!Array.isArray(data)) throw new ProtocolError("Gateway model list omitted its data array", { code: "invalid_model_list" });
  return Object.freeze({ object: "list", data: Object.freeze(data.map(parseModelItem)) });
}

export function parseModel(value: unknown): ModelInfo { return parseModelItem(value); }
