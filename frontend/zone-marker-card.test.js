import assert from "node:assert/strict";
import test from "node:test";

import { area, centre, fromMap, hull, inside, mapSize, outline, toMap } from "./zone-marker-card.js";

const VIEWS = [0, 1, 2, 3].flatMap((turn) => [false, true].map((mirror) => ({ turn, mirror })));

test("the outline of scattered points is the points on the outside", () => {
  const square = [[0, 0], [10, 0], [10, 10], [0, 10]];
  const found = hull([...square, [5, 5], [2, 7], [5, 0], [0, 0]]);
  assert.equal(found.length, 4);
  assert.deepEqual(new Set(found.map(String)), new Set(square.map(String)));
  assert.equal(area(found), 100);
});

test("a point is inside a zone only within its edges", () => {
  const corner = [[0, 0], [10, 0], [10, 4], [4, 4], [4, 10], [0, 10]];
  assert.equal(inside([2, 8], corner), true);
  assert.equal(inside([8, 2], corner), true);
  assert.equal(inside([8, 8], corner), false);
  assert.equal(inside([-1, 5], corner), false);
});

test("someone who stood still gets a zone around where they stood", () => {
  const zone = outline(Array.from({ length: 30 }, () => [40, 90]), 6);
  assert.equal(zone.length, 8);
  assert.equal(inside([40, 90], zone), true);
  assert.equal(inside([40 + 9, 90], zone), true);
  assert.equal(inside([40 + 20, 90], zone), false);
});

test("someone who moved about gets a zone that holds everywhere they were, with room to spare", () => {
  const readings = [];
  for (let x = -20; x <= 20; x += 4) for (let y = 60; y <= 90; y += 5) readings.push([x, y]);
  const zone = outline(readings, 6);
  assert.ok(zone.length <= 8);
  for (const reading of readings) assert.equal(inside(reading, zone), true);
  assert.equal(inside([0, 120], zone), false);
  assert.ok(area(zone) > area(hull(readings)));
});

test("one reading far from the rest does not stretch the zone", () => {
  const readings = Array.from({ length: 40 }, (_, i) => [(i % 8) * 3, 60 + Math.floor(i / 8) * 3]);
  const zone = outline([...readings, [140, 200]], 6);
  assert.equal(inside([120, 180], zone), false);
  assert.equal(inside(centre(readings), zone), true);
});

test("a zone is drawn with no more corners than asked for", () => {
  const circle = Array.from({ length: 40 }, (_, i) => [50 * Math.cos(i / 40 * 2 * Math.PI), 100 + 50 * Math.sin(i / 40 * 2 * Math.PI)]);
  assert.equal(outline(circle, 6, 6).length, 6);
});

test("every way of turning the map can be undone", () => {
  for (const view of VIEWS) {
    for (const point of [[0, 0], [-150, 0], [150, 240], [37, 112]]) {
      const [x, y] = fromMap(toMap(point, view, 300, 240), view, 300, 240);
      assert.ok(Math.abs(x - point[0]) < 1e-9 && Math.abs(y - point[1]) < 1e-9, JSON.stringify({ view, point }));
    }
  }
});

test("every position in the radar's view lands on the map", () => {
  for (const view of VIEWS) {
    const [across, down] = mapSize(view, 300, 240);
    for (const point of [[-150, 0], [150, 0], [-150, 240], [150, 240]]) {
      const [a, b] = toMap(point, view, 300, 240);
      assert.ok(a >= 0 && a <= across && b >= 0 && b <= down, JSON.stringify({ view, point }));
    }
  }
});

test("the radar sits at the top of an unturned map and mirroring swaps left and right", () => {
  assert.deepEqual(toMap([0, 0], { turn: 0, mirror: false }, 300, 240), [150, 0]);
  assert.deepEqual(toMap([-100, 50], { turn: 0, mirror: false }, 300, 240), [50, 50]);
  assert.deepEqual(toMap([-100, 50], { turn: 0, mirror: true }, 300, 240), [250, 50]);
  assert.deepEqual(toMap([0, 0], { turn: 2, mirror: false }, 300, 240), [150, 240]);
});
