// Unit tests for the chart module's pure helpers. Run: node --test tests/js/*.test.mjs
// (Node's built-in runner, no npm packages. Importing the module touches no DOM.)
import { test } from "node:test";
import assert from "node:assert/strict";

import { monthLabels, nearestIndex, niceTicks, toDate } from "../../app/static/chart.js";

test("toDate parses YYYY-MM-DD as a local date, not UTC", () => {
  const d = toDate("2026-11-23");
  assert.deepEqual([d.getFullYear(), d.getMonth(), d.getDate()], [2026, 10, 23]);
  const same = new Date(2026, 0, 5);
  assert.equal(toDate(same), same);
});

test("niceTicks picks round steps inside the range", () => {
  assert.deepEqual(niceTicks(190, 285), { ticks: [200, 225, 250, 275], decimals: 0 });
  assert.deepEqual(niceTicks(0.83, 1.27), { ticks: [1, 1.2], decimals: 2 });   // raw step 0.11 -> 0.2
});

test("niceTicks ticks always fall within [lo, hi]", () => {
  for (const [lo, hi] of [[1, 2], [12.3, 98.7], [1000, 1003], [-5, 5], [0.001, 0.002]]) {
    const { ticks } = niceTicks(lo, hi);
    assert.ok(ticks.length >= 2, `${lo}-${hi}: ${ticks}`);
    assert.ok(ticks.every((t) => t >= lo - 1e-9 && t <= hi + 1e-9), `${lo}-${hi}: ${ticks}`);
  }
});

test("niceTicks handles a flat range without looping", () => {
  assert.deepEqual(niceTicks(250, 250), { ticks: [250], decimals: 0 });
});

test("nearestIndex snaps to the closest point and clamps at the ends", () => {
  // 5 points over x = 50..450, so one every 100px.
  assert.equal(nearestIndex(50, 50, 400, 5), 0);
  assert.equal(nearestIndex(149, 50, 400, 5), 1);
  assert.equal(nearestIndex(251, 50, 400, 5), 2);
  assert.equal(nearestIndex(-100, 50, 400, 5), 0);
  assert.equal(nearestIndex(9999, 50, 400, 5), 4);
  assert.equal(nearestIndex(300, 50, 400, 1), 0);
});

test("monthLabels marks each new month, with the year in January", () => {
  const dates = ["2025-12-08", "2025-12-15", "2026-01-05", "2026-01-12", "2026-02-02"].map(toDate);
  const xs = [0, 100, 200, 300, 400];
  assert.deepEqual(monthLabels(dates, xs), [
    { index: 2, text: "Jan 2026" },
    { index: 4, text: "Feb" },
  ]);
});

test("monthLabels drops labels that would collide or overflow", () => {
  const dates = ["2026-01-26", "2026-02-02", "2026-03-02", "2026-04-06"].map(toDate);
  assert.deepEqual(monthLabels(dates, [0, 10, 30, 90], { minGap: 44 }).map((l) => l.text), ["Feb", "Apr"]);
  assert.deepEqual(monthLabels(dates, [0, 10, 60, 200], { maxX: 100 }).map((l) => l.text), ["Feb", "Mar"]);
});
