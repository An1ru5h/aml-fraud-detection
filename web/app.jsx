import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { ask, check, look, wake } from "./checker.js";
import { Cases } from "./cases.jsx";
import { Match } from "./match.jsx";
import { Top } from "./parts.jsx";
import { Start } from "./start.jsx";
import { count, number } from "./words.js";

function Busy({ text, progress }) {
  return (
    <>
      <Top />
      <main className="mx-auto flex max-w-2xl flex-col gap-5 px-5 py-20">
        <h1 className="text-3xl" role="status">{progress?.all ? `Checking the payments: ${number(progress.all - progress.done)} to go` : text}</h1>
        <progress className="h-3 w-full accent-link" aria-label="Progress" {...(progress?.all ? { max: progress.all, value: progress.done } : {})} />
      </main>
    </>
  );
}

function App() {
  const [view, setView] = useState({ name: "start" }), [problem, setProblem] = useState(""), [found, setFound] = useState(null), [warm, setWarm] = useState(false), [progress, setProgress] = useState(null);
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
  const finish = async notes => { setFound({ ...await check(setProgress), notes: notes ?? "" }); setView({ name: "cases" }); };
  const start = { name: "start" }, home = found ? { name: "add" } : start;

  const choose = run("Reading the file", home, async f => setView({ name: "match", file: await look(f), title: f.name }));
  const example = run("Opening the example", start, async () => { await ask("/page/example", {}); await finish(); });
  const load = run("Reading the payments", (_, before) => ({ ...view, before }), async body => {
    const done = await ask("/page/load", body);
    await finish([...done.notes, ...(done.already_stored ? [`${count(done.already_stored, "payment")} in this file had been added before.`] : [])].join(" "));
  });
  const clear = run("Deleting the payments", { name: "cases" }, async () => { await ask("/page/clear", {}); setFound(null); setView(start); });
  const back = () => { setProblem(""); setView(found ? { name: "cases" } : start); };

  return (
    <>
      {view.name === "busy" && <Busy text={warm ? view.text : "Getting ready. The first time can take up to a minute"} progress={progress} />}
      {(view.name === "start" || view.name === "add") && <Start adding={view.name === "add"} choose={choose} example={example} cancel={back} problem={problem} />}
      {view.name === "match" && <Match file={view.file} name={view.title} before={view.before} load={load} cancel={() => { setProblem(""); setView(home); }} problem={problem} />}
      {found && <div hidden={view.name !== "cases"}><Cases {...found} problem={problem} add={() => { setProblem(""); setView({ name: "add" }); }} clear={clear} /></div>}
    </>
  );
}

createRoot(document.getElementById("app")).render(<StrictMode><App /></StrictMode>);
