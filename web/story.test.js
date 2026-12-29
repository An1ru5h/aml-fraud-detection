import assert from "node:assert/strict";
import test from "node:test";
import { draw } from "./draw.js";
import { makeStory, readMoney, sceneAt } from "./story.js";

const pay = (from, to, paid, time = "2026-01-01 10:00") => ({ from, to, paid, time });
const ring = [pay("A", "M", "9,400.00 AUD"), pay("B", "M", "9,250.50 AUD"), pay("M", "N", "18,000.00 AUD"), pay("N", "A", "17,900.00 AUD")];
const at = (story, n, id) => sceneAt(story, n).blocks.find(b => b.id === id);

test("reads amounts", () => {
  assert.deepEqual(readMoney("28,000.00 US Dollar"), { amount: 28000, currency: "US Dollar" });
});

test("finds the middle account and who got money back", () => {
  const s = makeStory(ring);
  assert.equal(s.middle, "M");
  assert.deepEqual([...s.back], ["A"]);
  assert.deepEqual(s.sums.map(x => x.value), ["18,650.5 AUD", "18,000 AUD", "17,900 AUD"]);
});

test("labels only count payments that have started, and blocks grow with money received", () => {
  const s = makeStory(ring);
  assert.equal(at(s, 0, "M").sub, "");
  assert.equal(at(s, 1.5, "M").sub, "received 18,650.5");
  assert.ok(at(s, 1, "M").h < at(s, 2, "M").h);
  assert.equal(at(s, 4, "A").sub, "got 17,900 back");
  assert.equal(at(s, 3, "A").sub, "paid 9,400");
});

test("different currencies are never added or compared", () => {
  const s = makeStory([pay("A", "M", "100.00 AUD"), pay("B", "M", "9,000.00 JPY")]);
  assert.equal(s.mixed, true);
  assert.deepEqual(s.sums, []);
  assert.equal(new Set(sceneAt(s, 2).blocks.map(b => b.h)).size, 1);
});

test("many accounts are put together, and no money is lost", () => {
  const many = Array.from({ length: 30 }, (_, i) => pay(`Sender ${i}`, "M", `${100 + i}.00 AUD`));
  const s = makeStory(many), left = s.accounts.filter(a => a.side === "left");
  assert.equal(left.length, 9);
  assert.equal(left.at(-1).name, "+ 22 more");
  assert.equal(at(s, 30, "M").sub, "received 3,435");
});

test("a payment to yourself, and a single payment, can be drawn", () => {
  for (const list of [[pay("A", "A", "5.00 AUD")], [pay("A", "B", "5.00 AUD")]])
    for (const flat of [true, false]) assert.ok(draw(sceneAt(makeStory(list), 1), { flat }).box.every(Number.isFinite));
});
