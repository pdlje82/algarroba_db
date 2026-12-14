import test from "node:test";
import assert from "node:assert/strict";
import { dryYears, dryCsv } from "../src/dry-spells.js";

function rain(start, end, amount = 2) {
  return { start, end, series:{selected:Array((Date.parse(end)-Date.parse(start))/86400000+1).fill(amount)} };
}

test("dry runs include leap day, exclude threshold equality and retain the first tied spell", () => {
  const daily = rain("2020-01-01","2020-12-31",1);
  daily.series.selected.splice(58, 4, .25, 0, .5, 1);
  daily.series.selected.fill(.2, 200, 203);
  const [year] = dryYears(daily, 1);
  assert.deepEqual(year.spells.selected, {days:3, start:"2020-02-28", end:"2020-03-01", amount:.75, boundary:false});
  assert.equal(year.partial,false);
  assert.equal(dryYears(daily, 2)[0].selected, 366);
});

test("calendar and October water years count a December to January spell in their own windows", () => {
  const daily = rain("2019-01-01","2020-12-31");
  daily.series.selected.fill(0, 360, 370);
  assert.deepEqual(dryYears(daily,1).map(r => r.selected),[5,5]);
  const rows = dryYears(daily,1,true);
  assert.equal(rows[0].year,2020);
  assert.equal(rows[0].selected,10);
  assert.equal(rows[0].spells.selected.start,"2019-12-27");
  assert.equal(rows[0].spells.selected.end,"2020-01-05");
  assert.equal(rows[1].partial,true);
  assert.equal(rows[1].selected,0);
  assert.equal(rows[1].spells.selected.start,null);
});

test("missing is distinct from wet, and trailing data are visibly provisional in exports", () => {
  const daily = rain("2023-01-01","2024-02-29",0);
  const north = daily.series.selected;
  north[150] = null;
  daily.series = {north, south:north.map(() => 4)};
  const rows = dryYears(daily,1);
  assert.equal(rows[0].north,null);
  assert.equal(rows[0].south,0);
  assert.equal(rows[1].north,60);
  assert.equal(rows[1].spells.north.boundary,true);
  assert.equal(rows[1].partial,true);
  const csv = dryCsv(rows,1,false);
  assert.match(csv,/north,2023,Jan-Dec,1,2023-12-31,missing,,,,,/);
  assert.match(csv,/north,2024,Jan-Dec,1,2024-02-29,partial,60,2024-01-01,2024-02-29,0.000,true/);
});
