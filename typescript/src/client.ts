import type { GatewayConfig } from "./config.js";
import { parseModel, parseModelInfo, parseModelList, validateModelID, type ModelCatalog, type ModelInfo, type ModelList } from "./models.js";
import { ProtocolError, ValidationError } from "./errors.js";
import { JSONTransport, buildURL } from "./transport.js";

export interface RerankResult {
  readonly index: number;
  readonly relevance_score?: number;
  readonly score?: number;
  readonly document?: string | Record<string, unknown>;
  readonly [key: string]: unknown;
}
export interface RerankResponse {
  readonly results: readonly RerankResult[];
  readonly data?: readonly RerankResult[];
  readonly [key: string]: unknown;
}
export interface RerankRequest {
  readonly model: string;
  readonly query: string;
  readonly documents: readonly (string | Record<string, unknown>)[];
  readonly topN?: number;
  readonly topK?: number;
  readonly returnDocuments?: boolean;
}
export interface FIMCompletionRequest {
  readonly model: string;
  readonly prompt: string;
  readonly suffix?: string;
  readonly maxTokens?: number;
  readonly minTokens?: number;
  readonly temperature?: number;
  readonly topP?: number;
  readonly stop?: string | readonly string[];
  readonly randomSeed?: number;
  readonly seed?: number;
}

function parseRerank(value: unknown): RerankResponse {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new ProtocolError("Gateway rerank response was not an object", { code: "invalid_rerank" });
  const body = value as Record<string, unknown>;
  const results = body.results ?? body.data;
  if (!Array.isArray(results) || !results.every((entry) => {
    if (typeof entry !== "object" || entry === null || Array.isArray(entry)) return false;
    const item = entry as Record<string, unknown>;
    const score = item.relevance_score ?? item.score;
    return Number.isInteger(item.index) && (item.index as number) >= 0 && typeof score === "number" && Number.isFinite(score) &&
      (item.document === undefined || typeof item.document === "string" || (typeof item.document === "object" && item.document !== null && !Array.isArray(item.document)));
  })) throw new ProtocolError("Gateway rerank response contained invalid results", { code: "invalid_rerank" });
  return Object.freeze({ ...body, results: Object.freeze(results as RerankResult[]) }) as RerankResponse;
}

export class GatewayClient {
  readonly #config: GatewayConfig;
  readonly #transport: JSONTransport;

  constructor(config: GatewayConfig, fetchImpl?: typeof globalThis.fetch) {
    this.#config = config;
    this.#transport = new JSONTransport(config, fetchImpl);
  }

  async listModels(options: { signal?: AbortSignal } = {}): Promise<ModelList> {
    return parseModelList(await this.#transport.request("GET", buildURL(this.#config.baseURL, "models"), options));
  }

  async getModel(modelID: string, options: { signal?: AbortSignal } = {}): Promise<ModelInfo> {
    return parseModel(await this.#transport.request("GET", buildURL(this.#config.baseURL, "models", validateModelID(modelID)), options));
  }

  async getModelInfo(options: { signal?: AbortSignal } = {}): Promise<ModelCatalog> {
    const value = await this.#transport.request("GET", buildURL(this.#config.baseURL, "model", "info"), options);
    return parseModelInfo(value);
  }

  async rerank(request: RerankRequest, options: { signal?: AbortSignal } = {}): Promise<RerankResponse> {
    if (!request.model || !request.query || request.documents.length === 0) throw new ValidationError("Rerank requires model, query, and at least one document");
    if (!request.documents.every((item) => typeof item === "string" || (typeof item === "object" && item !== null && typeof item.text === "string"))) throw new ValidationError("Each rerank document must be text or an object with text");
    if ((request.topN !== undefined && (!Number.isInteger(request.topN) || request.topN < 1)) || (request.topK !== undefined && (!Number.isInteger(request.topK) || request.topK < 1))) throw new ValidationError("Rerank topN/topK must be positive integers");
    const body = { model: request.model, query: request.query, documents: request.documents,
      ...(request.topN === undefined ? {} : { top_n: request.topN }), ...(request.topK === undefined ? {} : { top_k: request.topK }),
      ...(request.returnDocuments === undefined ? {} : { return_documents: request.returnDocuments }) };
    return parseRerank(await this.#transport.request("POST", buildURL(this.#config.baseURL, "rerank"), { ...options, body }));
  }

  async fimCompletion(request: FIMCompletionRequest, options: { signal?: AbortSignal } = {}): Promise<Record<string, unknown>> {
    if (!request.model || typeof request.prompt !== "string") throw new ValidationError("FIM requires model and prompt");
    const body = { model: request.model, prompt: request.prompt,
      ...(request.suffix === undefined ? {} : { suffix: request.suffix }), ...(request.maxTokens === undefined ? {} : { max_tokens: request.maxTokens }),
      ...(request.minTokens === undefined ? {} : { min_tokens: request.minTokens }), ...(request.temperature === undefined ? {} : { temperature: request.temperature }),
      ...(request.topP === undefined ? {} : { top_p: request.topP }), ...(request.stop === undefined ? {} : { stop: request.stop }),
      ...(request.randomSeed === undefined ? {} : { random_seed: request.randomSeed }), ...(request.seed === undefined ? {} : { seed: request.seed }) };
    const value = await this.#transport.request("POST", buildURL(this.#config.baseURL, "fim", "completions"), { ...options, body });
    if (typeof value !== "object" || value === null || Array.isArray(value) || !Array.isArray((value as { choices?: unknown }).choices)) throw new ProtocolError("Gateway FIM response had an unexpected shape", { code: "invalid_fim" });
    return value as Record<string, unknown>;
  }

  streamFIMCompletion(request: FIMCompletionRequest, options: { signal?: AbortSignal } = {}): AsyncGenerator<unknown> {
    if (!request.model || typeof request.prompt !== "string") throw new ValidationError("FIM requires model and prompt");
    const body = { model: request.model, prompt: request.prompt, stream: true,
      ...(request.suffix === undefined ? {} : { suffix: request.suffix }), ...(request.maxTokens === undefined ? {} : { max_tokens: request.maxTokens }),
      ...(request.minTokens === undefined ? {} : { min_tokens: request.minTokens }), ...(request.temperature === undefined ? {} : { temperature: request.temperature }),
      ...(request.topP === undefined ? {} : { top_p: request.topP }), ...(request.stop === undefined ? {} : { stop: request.stop }),
      ...(request.randomSeed === undefined ? {} : { random_seed: request.randomSeed }), ...(request.seed === undefined ? {} : { seed: request.seed }) };
    return this.#transport.streamJSON(buildURL(this.#config.baseURL, "fim", "completions"), body, options);
  }

  close(): void {
    this.#transport.close();
  }
}
