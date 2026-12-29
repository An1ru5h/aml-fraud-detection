import { StrictMode, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { ask, check, look, wake } from "./checker.js";
import { Cases, caseKey, CHOICES } from "./cases.jsx";
import { Match } from "./match.jsx";
import { Page, Title } from "./parts.jsx";
import { Start } from "./start.jsx";
import { makeStory } from "./story.js";
import { count, number } from "./words.js";

function Busy({ text, progress }) {
  return (
    <div className="flex max-w-2xl grow flex-col justify-center gap-6 pb-20">
      <div role="status"><Title>{progress?.all ? `Checking the payments: ${number(progress.all - progress.done)} to go` : text}</Title></div>
      <progress className="h-3 w-full accent-gold" aria-label="Progress" {...(progress?.all ? { max: progress.all, value: progress.done } : {})} />
    </div>
  );
}

function App() {
  const [view, setView] = useState({ name: "start" }), [problem, setProblem] = useState(""), [found, setFound] = useState(null), [warm, setWarm] = useState(false), [progress, setProgress] = useState(null);
  const [at, setAt] = useState(0), [decisions, setDecisions] = useState({});
  useEffect(() => { wake().then(() => setWarm(true), () => {}); }, []);
  useEffect(() => { scrollTo({ top: 0 }); }, [view.name]);
  useEffect(() => { // a dropped file must not replace the page
    const stop = e => e.preventDefault();
    addEventListener("dragover", stop); addEventListener("drop", stop);
    return () => { removeEventListener("dragover", stop); removeEventListener("drop", stop); };
  }, []);

  /** Shows the progress page while something runs. If it fails, goes back and says why. */
  const run = (text, back, work) => async (...given) => {
    setProblem(""); setProgress(null); setView({ name: "busy", text });
    try { await work(...given); } catch (e) { setProblem(e.message); setView(typeof back === "function" ? back(...given) : back); }
  };
  const finish = async notes => { setFound({ ...await check(setProgress), notes: notes ?? "" }); setAt(0); setView({ name: "cases" }); };
  const start = { name: "start" }, home = found ? { name: "add" } : start;

  const choose = run("Reading the file", home, async f => setView({ name: "match", file: await look(f), title: f.name }));
  const example = run("Opening the example", start, async () => { await ask("/page/example", {}); await finish(); });
  const load = run("Reading the payments", (_, before) => ({ ...view, before }), async body => {
    const done = await ask("/page/load", body);
    await finish([...done.notes, ...(done.already_stored ? [`${count(done.already_stored, "payment")} in this file had been added before.`] : [])].join(" "));
  });
  const clear = run("Deleting the payments", { name: "cases" }, async () => { await ask("/page/clear", {}); setFound(null); setDecisions({}); setView(start); });
  const back = () => { setProblem(""); setView(found ? { name: "cases" } : start); };

  const add = () => { setProblem(""); setView(home); };

  const cases = found?.cases ?? [], c = cases[at], middles = useMemo(() => cases.map(x => makeStory(x.payments).middle), [cases]);
  const listed = view.name === "cases" ? cases.map((x, i) => ({ key: caseKey(x), title: x.title, middle: middles[i], here: x === c, open: () => { setAt(i); scrollTo({ top: 0 }); }, decided: CHOICES[decisions[caseKey(x)]?.choice]?.[1] })) : [];
  const busy = view.name === "busy", step = { start: 1, add: 1, match: 2, cases: 3 }[view.name];

  return (
    <Page step={step} go={busy ? [] : [add, null, found && back]} cases={listed}>
      {busy && <Busy text={warm ? view.text : "Getting ready. The first time can take up to a minute"} progress={progress} />}
      {step === 1 && <Start key={view.name} adding={view.name === "add"} choose={choose} example={example} cancel={back} problem={problem} />}
      {step === 2 && <Match file={view.file} name={view.title} before={view.before} load={load} cancel={add} problem={problem} />}
      {step === 3 && <Cases {...found} c={c} decisions={decisions} decide={d => setDecisions({ ...decisions, [caseKey(c)]: d })} problem={problem} add={add} clear={clear} />}
    </Page>
  );
}

createRoot(document.getElementById("app")).render(<StrictMode><App /></StrictMode>);
