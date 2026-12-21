import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { AuthenticationError, GatewayConfig, aidomeTokenProvider } from "../src/index.js";
import { resolveToken } from "../src/auth.js";

const SERVER = "https://aidome.example.test";

/** A stand-in for aidome-token: logs its argv, then runs `body` with `n` = call number. */
const fakeHelper = (body: string): { command: string[]; calls: () => string[][] } => {
  const dir = mkdtempSync(join(tmpdir(), "aidome-token-fake-"));
  const script = join(dir, "fake.mjs");
  const log = join(dir, "calls.log");
  writeFileSync(
    script,
    [
      'import { appendFileSync, existsSync, readFileSync } from "node:fs";',
      `const log = ${JSON.stringify(log)};`,
      "appendFileSync(log, JSON.stringify(process.argv.slice(2)) + '\\n');",
      "const n = readFileSync(log, 'utf8').trim().split('\\n').length;",
      body,
    ].join("\n"),
  );
  return {
    command: [process.execPath, script],
    calls: () => (existsSync(log) ? readFileSync(log, "utf8").trim().split("\n").map((line) => JSON.parse(line) as string[]) : []),
  };
};

const tokenJson = (lifetime = 3600): string =>
  `console.log(JSON.stringify({ access_token: "token-" + n, token_type: "Bearer", expires_in: ${lifetime} }));`;

test("aidome-token provider runs the helper once and caches the token", () => {
  const fake = fakeHelper(tokenJson());
  const provider = aidomeTokenProvider({ server: SERVER, command: fake.command });
  assert.equal(provider(), "token-1");
  assert.equal(provider(), "token-1");
  assert.deepEqual(fake.calls(), [["--format", "json", `--server=${SERVER}`]]);
});

test("aidome-token provider refreshes once within the margin of expiry", (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: 1_000_000 });
  const fake = fakeHelper(tokenJson(600));
  const provider = aidomeTokenProvider({ server: SERVER, command: fake.command, refreshMarginSeconds: 60 });
  assert.equal(provider(), "token-1");
  t.mock.timers.tick(539_000);
  assert.equal(provider(), "token-1");
  t.mock.timers.tick(1_000);
  assert.equal(provider(), "token-2");
  assert.equal(fake.calls().length, 2);
});

test("aidome-token provider does not cache a token shorter than the margin", () => {
  const fake = fakeHelper(tokenJson(30));
  const provider = aidomeTokenProvider({ server: SERVER, command: fake.command, refreshMarginSeconds: 60 });
  assert.equal(provider(), "token-1");
  assert.equal(provider(), "token-2");
});

test("aidome-token provider without a server leaves AIDOME_SERVER to the helper", () => {
  const fake = fakeHelper(tokenJson());
  aidomeTokenProvider({ command: fake.command, extraArgs: ["--device-code"] })();
  assert.deepEqual(fake.calls(), [["--format", "json", "--device-code"]]);
});

test("aidome-token provider keeps a server that starts with a dash as one argument", () => {
  const fake = fakeHelper(tokenJson());
  aidomeTokenProvider({ server: "--logout", command: fake.command })();
  assert.deepEqual(fake.calls(), [["--format", "json", "--server=--logout"]]);
});

test("aidome-token provider works as a GatewayConfig token provider", () => {
  const fake = fakeHelper(tokenJson());
  const config = new GatewayConfig({ baseURL: "https://gateway.example.test/v1", tokenProvider: aidomeTokenProvider({ server: SERVER, command: fake.command }) });
  assert.equal(resolveToken(config.tokenProvider), "token-1");
});

const failures: [string, RegExp][] = [
  ["process.exit(3);", /exit code 3/],
  ['console.log("not json");', /not JSON/],
  ['console.log("[1]");', /not a token/],
  ["console.log(JSON.stringify({ expires_in: 60 }));", /no access token/],
  ['console.log(JSON.stringify({ access_token: "", expires_in: 60 }));', /no access token/],
  ['console.log(JSON.stringify({ access_token: "secret-value" }));', /no token lifetime/],
  ['console.log(JSON.stringify({ access_token: "secret-value", expires_in: "60" }));', /no token lifetime/],
];
for (const [body, message] of failures) {
  test(`aidome-token provider fails without the token: ${message.source}`, () => {
    const provider = aidomeTokenProvider({ server: SERVER, command: fakeHelper(body).command });
    assert.throws(provider, (error: unknown) => error instanceof AuthenticationError && message.test(error.message) && !error.message.includes("secret-value"));
  });
}

test("aidome-token provider does not cache a failure", () => {
  const fake = fakeHelper(`if (n === 1) process.exit(1);\n${tokenJson()}`);
  const provider = aidomeTokenProvider({ server: SERVER, command: fake.command });
  assert.throws(provider, AuthenticationError);
  assert.equal(provider(), "token-2");
});

test("aidome-token provider says when the helper is missing", () => {
  const provider = aidomeTokenProvider({ server: SERVER, command: join(tmpdir(), "no-such-aidome-token") });
  assert.throws(provider, /not found/);
});

test("aidome-token provider times out a helper that hangs", () => {
  const provider = aidomeTokenProvider({ server: SERVER, command: fakeHelper("setTimeout(() => {}, 30_000);").command, timeoutMs: 500 });
  assert.throws(provider, /in time/);
});

test("aidome-token provider rejects bad arguments", () => {
  for (const options of [{ server: "" }, { server: "  " }, { command: [] }, { command: [""] }, { refreshMarginSeconds: -1 }, { timeoutMs: 0 }]) {
    assert.throws(() => aidomeTokenProvider(options), `${JSON.stringify(options)} was accepted`);
  }
});
