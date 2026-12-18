import type { GatewayConfig } from "./config.js";
import { parseModel, parseModelList, validateModelID, type ModelInfo, type ModelList } from "./models.js";
import { JSONTransport, buildURL } from "./transport.js";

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

  close(): void {
    this.#transport.close();
  }
}
