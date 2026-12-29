// The geometry of the map: turns blocks and arrows into flat shapes. No 3D library is needed for this.
const round = n => Math.round(n * 10) / 10;

export function draw({ blocks, arrows }, { turn = 0, flat = false, zoom = 1 }) {
  const c = Math.cos(flat ? 0 : turn), s = Math.sin(flat ? 0 : turn), deep = flat ? 1 : 0.6, high = flat ? 0 : 0.8;
  const at = (x, y, z) => [x * c - y * s, (x * s + y * c) * deep - z * high];
  const text = points => points.map(p => p.map(round).join(",")).join(" ");
  const box = [Infinity, Infinity, -Infinity, -Infinity];
  const seen = ([x, y]) => { box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y); box[2] = Math.max(box[2], x); box[3] = Math.max(box[3], y); };

  const reach = Math.max(396, ...blocks.map(b => Math.abs(b.y) + 120)), floor = [];
  for (let g = -Math.ceil(reach / 72) * 72; g <= reach; g += 72) {
    floor.push(text([at(-396, g, 0), at(396, g, 0)]));
    if (Math.abs(g) <= 396) floor.push(text([at(g, -reach, 0), at(g, reach, 0)]));
  }

  const faces = [];
  for (const b of blocks.toSorted((p, q) => p.x * s + p.y * c - (q.x * s + q.y * c))) {
    const [top, light, dark] = b.gold ? ["#ffd98a", "#e2a531", "#ad7714"] : ["#e2f1ec", "#9cc4bb", "#649a95"];
    const q = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, y]) => [x * b.w, y * b.w]);
    faces.push({ points: text(q.map(([x, y]) => at(b.x + x * 1.35, b.y + y * 1.35, 0))), fill: "#061c1d" });
    if (!flat) [[0, 1, 0, -1], [1, 2, 1, 0], [2, 3, 0, 1], [3, 0, -1, 0]].forEach(([i, j, x, y]) => {
      if (x * s + y * c <= 0.001) return;
      const side = [[q[i], 0], [q[j], 0], [q[j], b.h], [q[i], b.h]].map(([p, z]) => at(b.x + p[0], b.y + p[1], z));
      faces.push({ points: text(side), fill: x * c - y * s > 0 ? dark : light });
    });
    const lid = q.map(([x, y]) => at(b.x + x, b.y + y, b.h));
    lid.forEach(seen);
    faces.push({ points: text(lid), fill: top });
  }

  const find = Object.fromEntries(blocks.map(b => [b.id, b])), shadows = [], lines = [];
  for (const m of arrows) {
    if (m.part <= 0) continue;
    const a = find[m.a], b = find[m.b], points = [];
    const steps = flat ? 1 : 30, stop = flat ? 1 - (b.w + 12) / Math.hypot(b.x - a.x, b.y - a.y) : 1; // flat arrows stop at the edge
    for (let i = 0; i <= steps; i++) {
      const u = m.part * stop * (i / steps);
      points.push(at(a.x + (b.x - a.x) * u, a.y + (b.y - a.y) * u, a.h + (b.h + 7 - a.h) * u + 4 * m.up * u * (1 - u)));
    }
    points.forEach(seen);
    if (!flat) shadows.push(text([at(a.x, a.y, 0), at(a.x + (b.x - a.x) * m.part, a.y + (b.y - a.y) * m.part, 0)]));
    lines.push({ points: text(points), gold: m.gold, w: m.w });
  }

  const labels = blocks.map(b => {
    const w = (Math.max(b.name.length * 8.6, b.sub.length * 7.4) + 20) * zoom, h = (b.sub ? 42 : 27) * zoom, [x, y] = at(b.x, b.y, b.h), base = at(b.x, b.y, 0);
    const l = b.side === "left"
      ? { x: x - b.w * 1.45 - w - 4, y: y - h / 2 }
      : { x: x - w / 2, y: base[1] + b.w * (flat ? 1.35 : 0.95) + 8 };
    seen([l.x, l.y]); seen([l.x + w, l.y + h]);
    return { id: b.id, ...l, w, h, name: b.name, sub: b.sub, gold: b.gold };
  });
  return { floor, faces, shadows, lines, labels, box };
}
