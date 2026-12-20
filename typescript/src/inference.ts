import Anthropic from "@anthropic-ai/sdk";
import OpenAI from "openai";
import type { GatewayConfig } from "./config.js";
import { resolveToken } from "./auth.js";
import { createGatewayFetch } from "./transport.js";

/** Return the official OpenAI client, pointed at exactly the configured Gateway /v1 URL. */
export function createOpenAIClient(config: GatewayConfig): OpenAI {
  return new OpenAI({
    apiKey: resolveToken(config.tokenProvider),
    baseURL: config.baseURL,
    timeout: config.timeoutMs,
    maxRetries: 0,
    fetch: createGatewayFetch(config),
  });
}

/** The official Node client exposes Promise-based calls for all operations. */
export const createAsyncOpenAIClient = createOpenAIClient;

/** Return the official Anthropic client using the Gateway's Bearer Messages dialect. */
export function createAnthropicClient(config: GatewayConfig): Anthropic {
  return new Anthropic({
    authToken: resolveToken(config.tokenProvider),
    baseURL: config.baseURL.replace(/\/v1$/, ""),
    timeout: config.timeoutMs,
    maxRetries: 0,
    defaultHeaders: { "anthropic-version": "2023-06-01" },
    fetch: createGatewayFetch(config),
  });
}
