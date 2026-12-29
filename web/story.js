// Turns the payments of one case into accounts and moves for the map. Nothing here is about drawing.
import { number, short } from "./words.js";

const MOST = 8; // accounts drawn on each side; the rest are put together as one block

export function readMoney(paid) {
  const [, amount, currency] = paid.match(/^(-?[\d,.]+)\s*(.*)$/) ?? [];
  return { amount: Number((amount ?? "0").replaceAll(",", "")) || 0, currency: currency ?? "" };
}

export function makeStory(payments) {
  const moves = payments.map(p => ({ ...readMoney(p.paid), from: p.from, to: p.to, time: p.time }));
  const currencies = [...new Set(moves.map(m => m.currency))];
  const mixed = currencies.length > 1; // amounts in different currencies can't be added or compared
  const total = (test) => moves.filter(test).reduce((a, m) => a + m.amount, 0);
  const names = [...new Set(moves.flatMap(m => [m.from, m.to]))];
  const links = name => moves.filter(m => m.from === name || m.to === name).length;
  const middle = names.toSorted((a, b) => links(b) - links(a) || (mixed ? 0 : total(m => m.to === b) - total(m => m.to === a)))[0];

  // Left: money reaches the middle from here. Right: everyone else.
  const left = names.filter(n => n !== middle && moves.some(m => m.from === n && m.to === middle));
  const right = names.filter(n => n !== middle && !left.includes(n));
  const weight = n => (mixed ? links(n) : total(m => m.from === n || m.to === n));
  const alias = {};
  const side = (list, where) => {
    const kept = list.length > MOST + 1 ? new Set(list.toSorted((a, b) => weight(b) - weight(a)).slice(0, MOST)) : new Set(list);
    const shown = list.filter(n => kept.has(n)).map(n => ({ id: n, name: short(n), side: where }));
    const rest = list.filter(n => !kept.has(n));
    if (rest.length) {
      rest.forEach(n => { alias[n] = `more-${where}`; });
      shown.push({ id: `more-${where}`, name: `+ ${rest.length} more`, side: where });
    }
    return shown;
  };
  const accounts = [...side(left, "left"), { id: middle, name: short(middle), side: "middle" }, ...side(right, "right")];
  const drawn = moves.map(m => ({ ...m, a: alias[m.from] ?? m.from, b: alias[m.to] ?? m.to }));

  // Someone who paid the middle account, and later received money
  const back = left.map(name => {
    const first = moves.findIndex(m => m.from === name && m.to === middle);
    const later = moves.filter((m, i) => i > first && m.to === name);
    return later.length ? { name, paid: total(m => m.from === name), got: later.reduce((a, m) => a + m.amount, 0) } : null;
  }).filter(Boolean);

  const say = n => `${number(n)}${currencies[0] ? " " + currencies[0] : ""}`;
  const sums = mixed ? [] : [
    { name: `Paid in to ${middle}`, value: total(m => m.to === middle) },
    { name: `Sent on by ${middle}`, value: total(m => m.from === middle) },
    ...back.slice(0, 2).map(b => ({ name: `Back to ${b.name}, who paid ${number(b.paid)}`, value: b.got, key: true })),
  ].filter(s => s.value).map(s => ({ ...s, value: say(s.value) }));
  return { accounts, moves: drawn, middle, back: new Set(back.map(b => b.name)), sums, mixed };
}

/** What the map shows after `at` payments. 2.5 means the third payment is half way. */
export function sceneAt(story, at) {
  const { accounts, moves, middle, back, mixed } = story;
  const part = i => Math.max(0, Math.min(1, at - i));
  const got = {}, said = {}, paid = {}, all = {};
  moves.forEach((m, i) => {
    all[m.b] = (all[m.b] ?? 0) + m.amount;
    got[m.b] = (got[m.b] ?? 0) + m.amount * part(i);
    if (part(i) > 0) { // the label counts whole payments only
      paid[m.a] = (paid[m.a] ?? 0) + m.amount;
      said[m.b] = (said[m.b] ?? 0) + m.amount;
    }
  });
  const tallest = Math.max(1, ...Object.values(all)), largest = Math.max(1, ...moves.map(m => m.amount));
  const place = { left: accounts.filter(a => a.side === "left"), right: accounts.filter(a => a.side === "right") };
  const spot = a => {
    if (a.side === "middle") return { x: 0, y: 0, w: 40 };
    const list = place[a.side], i = list.indexOf(a), gap = list.length > 5 ? 110 : list.length > 2 ? 135 : 280;
    return { x: a.side === "left" ? -215 : 270, y: (i - (list.length - 1) / 2) * gap, w: a.side === "left" ? 24 : 30 };
  };
  const blocks = accounts.map(a => {
    const r = said[a.id] ?? 0, cameBack = back.has(a.id) && r > 0;
    const under = mixed ? "" : cameBack ? `got ${number(r)} back` : r ? `received ${number(r)}` : paid[a.id] ? `paid ${number(paid[a.id])}` : "";
    return { ...a, ...spot(a), h: mixed ? 30 : 7 + ((got[a.id] ?? 0) / tallest) * 180, sub: under, gold: a.id === middle || cameBack };
  });
  const arrows = moves.map((m, i) => ({
    a: m.a, b: m.b, part: part(i), gold: back.has(m.b) && m.b !== middle,
    up: back.has(m.b) ? 150 : 55, w: mixed ? 4 : 2.5 + 4.5 * Math.sqrt(m.amount / largest),
  })).filter(m => m.a !== m.b);
  return { blocks, arrows };
}
