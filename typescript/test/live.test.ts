import assert from "node:assert/strict";
import test from "node:test";
import { GatewayClient, GatewayConfig } from "../src/index.js";

test("live model list against an authorized Gateway", { skip: process.env.AIDOME_GATEWAY_LIVE !== "1" }, async () => {
  const baseURL = process.env.AIDOME_GATEWAY_BASE_URL;
  const token = process.env.AIDOME_GATEWAY_TOKEN;
  assert.ok(baseURL, "AIDOME_GATEWAY_BASE_URL is required when the live suite is enabled");
  assert.ok(token, "AIDOME_GATEWAY_TOKEN is required when the live suite is enabled");
  const client = new GatewayClient(new GatewayConfig({ baseURL, tokenProvider: () => token }));
  try {
    assert.equal((await client.listModels()).object, "list");
  } finally {
    client.close();
  }
});
