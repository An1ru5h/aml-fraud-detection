import { useEffect, useMemo, useRef, useState } from "react";
import { draw } from "./draw.js";
import { Button } from "./parts.jsx";
import { day, number } from "./words.js";
import { sceneAt } from "./story.js";

const TURN = { start: -0.42, min: -0.44, max: 0.32 };
const keep = t => Math.max(TURN.min, Math.min(TURN.max, t));
const lessMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

const thin = scene => ({ ...scene, blocks: scene.blocks.map(b => ({ ...b, x: b.x * 0.55, y: b.y * 1.2 })) }); // for a phone

/** The picture alone. `scene` comes from sceneAt(). `whole` is the scene at the end, so the view stays still while it plays. */
export function Picture({ scene, whole = scene, turn, flat, label, ...rest }) {
  const holder = useRef(null), [wide, setWide] = useState(800);
  useEffect(() => {
    const watch = new ResizeObserver(([e]) => setWide(e.contentRect.width));
    watch.observe(holder.current);
    return () => watch.disconnect();
  }, []);
  const phone = wide < 560, look = { turn, flat, zoom: phone ? 1.3 : 1 }, fit = phone ? thin : x => x;
  const { floor, faces, shadows, lines, labels } = draw(fit(scene), look), { box } = draw(fit(whole), look);
  const pad = 14, view = [box[0] - pad, box[1] - pad, box[2] - box[0] + 2 * pad, box[3] - box[1] + 2 * pad];
  return (
    <div ref={holder} className="overflow-hidden">
      <svg viewBox={view.join(" ")} role="img" aria-label={label} className="mx-auto block max-h-[660px] w-full overflow-visible select-none" {...rest}>
        <defs>
          <marker id="blue" markerUnits="userSpaceOnUse" markerWidth="18" markerHeight="18" refX="12" refY="9" orient="auto"><path d="M2 2l13 7-13 7z" fill="#9db7ff" /></marker>
          <marker id="gold" markerUnits="userSpaceOnUse" markerWidth="22" markerHeight="22" refX="13" refY="11" orient="auto"><path d="M2 2l17 9-17 9z" fill="#ffd23f" /></marker>
        </defs>
        <g fill="none" stroke="#35327d">{floor.map((p, i) => <polyline key={i} points={p} />)}</g>
        <g fill="none" stroke="#15133f" strokeWidth="5">{shadows.map((p, i) => <polyline key={i} points={p} />)}</g>
        {faces.map((f, i) => <polygon key={i} points={f.points} fill={f.fill} />)}
        {lines.map((l, i) => <polyline key={i} points={l.points} fill="none" stroke={l.gold ? "#ffd23f" : "#9db7ff"} strokeWidth={l.w} strokeLinecap="round" strokeLinejoin="round" markerEnd={`url(#${l.gold ? "gold" : "blue"})`} />)}
        {labels.map(l => (
          <g key={l.id} fill="#1c1a4a" textAnchor="middle">
            <rect x={l.x} y={l.y} width={l.w} height={l.h} rx="8" fill={l.gold ? "#ffd23f" : "#ffffff"} />
            <text x={l.x + l.w / 2} y={l.y + 18 * look.zoom} fontSize={15 * look.zoom} fontWeight="600">{l.name}</text>
            {l.sub && <text x={l.x + l.w / 2} y={l.y + 35 * look.zoom} fontSize={14 * look.zoom}>{l.sub}</text>}
          </g>
        ))}
      </svg>
    </div>
  );
}

export function MoneyMap({ payments, story }) {
  const last = story.moves.length;
  const [at, setAt] = useState(last), [going, setGoing] = useState(false), [flat, setFlat] = useState(false), [turn, setTurn] = useState(TURN.start);
  const from = useRef(null);

  useEffect(() => {
    if (!going) return;
    if (lessMotion()) { // one payment at a time, with nothing moving
      const id = setInterval(() => setAt(a => Math.min(last, Math.floor(a) + 1)), 900);
      return () => clearInterval(id);
    }
    const each = Math.min(900, 14000 / last); // milliseconds for one payment
    let id, before;
    const step = now => { setAt(a => Math.min(last, a + (now - (before ?? now)) / each)); before = now; id = requestAnimationFrame(step); };
    id = requestAnimationFrame(step);
    return () => cancelAnimationFrame(id);
  }, [going, last]);
  useEffect(() => { if (going && at >= last) setGoing(false); }, [going, at, last]);

  const scene = useMemo(() => sceneAt(story, at), [story, at]), whole = useMemo(() => sceneAt(story, last), [story, last]);
  const now = payments[Math.ceil(at) - 1];
  const said = now ? `${now.from} paid ${now.to} ${now.paid}` : "Nothing has happened yet";
  const play = () => { if (!going && at >= last) setAt(0); setGoing(!going); };
  const grab = e => { if (!flat) { from.current = { x: e.clientX, turn }; e.currentTarget.setPointerCapture(e.pointerId); } };
  const drag = e => { if (from.current) setTurn(keep(from.current.turn - (e.clientX - from.current.x) * 0.003)); };
  const drop = () => { from.current = null; };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p className="text-night-soft">{story.mixed ? "These payments are in different currencies, so the blocks are all the same height." : flat ? "Thicker lines are bigger payments." : "Taller block = more money received. Drag to turn."}</p>
        <div className="flex flex-wrap gap-2">
          {!flat && <><Button kind="night" onClick={() => setTurn(t => keep(t + 0.14))}>Turn left</Button><Button kind="night" onClick={() => setTurn(t => keep(t - 0.14))}>Turn right</Button></>}
          <Button kind="night" onClick={() => setFlat(!flat)}>{flat ? "3D map" : "Flat map"}</Button>
        </div>
      </div>
      <Picture scene={scene} whole={whole} turn={turn} flat={flat} label={"Map of the money. " + scene.blocks.map(b => `${b.name} ${b.sub}`.trim()).join(", ")}
        onPointerDown={grab} onPointerMove={drag} onPointerUp={drop} onPointerCancel={drop} style={{ touchAction: "pan-y", cursor: flat ? "default" : "grab" }} />
      <div className="flex items-center gap-4">
        <Button className="min-w-26 shrink-0" onClick={play}>{going ? "Pause" : at >= last || at === 0 ? "Play" : "Go on"}</Button>
        <label className="flex min-w-0 grow flex-col">
          <span className="flex flex-wrap justify-between gap-x-5"><strong className="font-semibold">{now ? day(now.time) : "Before the first payment"}</strong><span className="wrap-anywhere">{said}</span></span>
          <input type="range" min="0" max={last} step="0.01" value={at} aria-label="Move through the payments" aria-valuetext={`${number(Math.ceil(at))} of ${last}. ${said}`}
            onKeyDown={e => { const by = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key]; if (by) { e.preventDefault(); setGoing(false); setAt(a => Math.max(0, Math.min(last, by > 0 ? Math.floor(a) + 1 : Math.ceil(a) - 1))); } }}
            onChange={e => { setGoing(false); setAt(Number(e.target.value)); }} className="h-11 w-full cursor-pointer accent-gold" />
        </label>
      </div>
    </div>
  );
}
