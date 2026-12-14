import test from "node:test";
import assert from "node:assert/strict";
import { glossary, splitTerms } from "../src/glossary.js";

const matches = text => splitTerms(text).filter((_, i) => i % 2);

test("all definitions have a working token, explanatory text and a secure reference", () => {
  for (const [token, { name, description, url }] of glossary) {
    assert.deepEqual(matches(token), [token]);
    assert.ok(name.length > token.length && description.length > 25, token);
    assert.equal(new URL(url).protocol, "https:");
  }
});

test("full terms, adjacent abbreviations and punctuation retain their original wording", () => {
  const text = "NASA HLS (LP DAAC) · ΔNDVI, NDVI / NDMI · PTI-grid · ERA5-Land · Level-2A";
  assert.deepEqual(matches(text), ["NASA", "HLS", "LP DAAC", "ΔNDVI", "NDVI", "NDMI", "PTI-grid", "ERA5-Land", "Level-2A"]);
  assert.equal(splitTerms(text).join(""), text);
  assert.equal(glossary.get("L2A"), glossary.get("Level-2A"));
});

test("recognize independent fields within scene and emergency IDs without guessing substrings", () => {
  assert.deepEqual(matches("HLS.L30.T30SWF.2017003T104413.v2.0"), ["HLS", "L30"]);
  assert.deepEqual(matches("EMSR370_AOI01_GRA · QA_PIXEL and QA_RADSAT"), ["EMSR370", "AOI01", "GRA", "QA_PIXEL", "QA_RADSAT"]);
  assert.deepEqual(matches("INSPIRE PNOA SIPob MUCVA25 MDT05 AL20"), ["INSPIRE", "PNOA", "SIPob", "MUCVA25", "MDT05", "AL20"]);
  assert.deepEqual(matches("CHLS NIR2 REASSIGN FIREDIAM EMSR1234 ΔNDVIx ÉNDVI ROI GeoTIFF EPSG fps"), []);
});
