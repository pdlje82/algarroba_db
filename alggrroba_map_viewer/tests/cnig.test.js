// Exercise the worker protocol without starting a browser or sending a request.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import test from "node:test";

const script = fileURLToPath(new URL("../cnig_download.mjs", import.meta.url));
const download = {
  action: "download", session: {cookies: [{value: "never-echo-this"}]}, cancel: script,
  name: "MDT50CM-ETRS89-H30-1044-7-3-COB3-V1.tif", destination: script + ".part",
};

function run(changes) {
  const result = spawnSync(process.execPath, [script], {input: JSON.stringify({...download, ...changes}),
    encoding: "utf8", windowsHide: true, timeout: 5000});
  assert.equal(result.status, 0);
  assert.equal(result.stderr, "");
  assert.doesNotMatch(result.stdout, /never-echo-this/);
  const reply = JSON.parse(result.stdout);
  assert.equal(reply.type, "error");
  return reply.code;
}

test("CNIG rejects arbitrary downloads without echoing session details", () => {
  for (const invalid of [{name:"../" + download.name}, {action:"other"}, {destination:"relative.part"},
    {destination:script}, {name:download.name.replace("H30", "H31")}]) {
    assert.equal(run(invalid), "failed");
  }
});

test("CNIG honours cancellation before browser launch", () => {
  // The cancel sentinel points at the connector itself, which already exists.
  assert.equal(run({action: "connect"}), "cancelled");
  assert.equal(run({}), "cancelled");
});
