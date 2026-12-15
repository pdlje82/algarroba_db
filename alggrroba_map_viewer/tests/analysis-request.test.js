import assert from "node:assert/strict";
import test from "node:test";
import {analysisRequest} from "../src/analysis-request.js";

function stream(rows) {
  const bytes = new TextEncoder().encode(rows.map(row => JSON.stringify(row) + "\n").join(""));
  return new Response(new ReadableStream({
    start(controller) {
      // Deliberately split every UTF-8 code point and line boundary across reads.
      for (const byte of bytes) controller.enqueue(new Uint8Array([byte]));
      controller.close();
    }
  }), {headers:{"Content-Type":"application/x-ndjson; charset=utf-8"}});
}

test("reports only progress, preserving split UTF-8 labels and missing values", async t => {
  const controller = new AbortController();
  const updates = [];
  const messages = [{progress:{label:"Reading Almería",done:1,total:2,unit:"tiles"}},
    {tick:true},{result:{series:[0, null, 2.5]}}];
  t.mock.method(globalThis, "fetch", async (path, options) => {
    assert.equal(path, "/api/eco/terrain-analysis");
    assert.equal(options.signal, controller.signal);
    assert.equal(options.headers.Accept, "application/x-ndjson");
    assert.equal(options.headers["X-Map-Import-Token"], "test");
    assert.deepEqual(JSON.parse(options.body), {selection:1});
    return stream(messages);
  });
  const result = await analysisRequest("terrain-analysis",{selection:1},"test",controller.signal,
    item => updates.push(item));
  assert.deepEqual(result, messages[2].result);
  assert.equal(updates.length, 1);
  const {startedAt, ...fields} = updates[0];
  assert.ok(Number.isFinite(startedAt));
  assert.deepEqual(fields, messages[0].progress);
});

test("supports pre-streaming servers and explains missing terrain support", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json({series:[1]}));
  assert.deepEqual(await analysisRequest("inspect",{},"test"), {series:[1]});
  t.mock.method(globalThis, "fetch", async () => Response.json({error:"Unknown"}, {status:404}));
  await assert.rejects(analysisRequest("terrain-analysis",{},"test"), /launcher/);
});

test("surfaces worker errors and incomplete streams", async t => {
  t.mock.method(globalThis, "fetch", async () => stream([{error:"Invalid area"}]));
  await assert.rejects(analysisRequest("inspect",{},"test"), /Invalid area/);
  t.mock.method(globalThis, "fetch", async () => stream([{tick:true}]));
  await assert.rejects(analysisRequest("inspect",{},"test"), /stopped/);
});

test("an aborted reader ignores a pending result", async t => {
  const controller = new AbortController();
  t.mock.method(globalThis, "fetch", async () => stream([{progress:{label:"Running"}},{result:[1]}]));
  await assert.rejects(analysisRequest("rain-events",{},"test",controller.signal,
    () => controller.abort()), {name:"AbortError"});
});
