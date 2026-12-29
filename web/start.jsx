import { useRef, useState } from "react";
import { Picture } from "./map.jsx";
import { Button, Problem, Title } from "./parts.jsx";

const block = (id, name, x, y, w, h, side, gold = false) => ({ id, name, sub: "", x, y, w, h, side, gold });
const SHOWN = {
  blocks: [block("a", "Sender 1", -190, -150, 26, 80, "left", true), block("b", "Sender 2", -190, 0, 26, 7, "left"), block("c", "Sender 3", -190, 150, 26, 7, "left"),
    block("m", "One account", 0, 0, 42, 150, "middle", true), block("n", "Another", 190, 0, 32, 85, "right")],
  arrows: [["a", "m", 45, 4], ["b", "m", 45, 4], ["c", "m", 45, 4], ["m", "n", 50, 7], ["n", "a", 130, 7, true]].map(([a, b, up, w, gold]) => ({ a, b, up, w, gold, part: 1 })),
};

export function Start({ choose, example, problem, adding, cancel }) {
  const input = useRef(null), [over, setOver] = useState(false);
  const drop = e => { e.preventDefault(); setOver(false); if (e.dataTransfer.files[0]) choose(e.dataTransfer.files[0]); };
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-x-10 gap-y-6">
        <div className="grow basis-80">
          <Title text={adding ? "They are checked together with the ones you already added. A payment that is already here isn't counted twice." : "Add your payments. You get a map of anything that looks unusual, and you decide what it means."}>
            {adding ? "Add more payments" : "See where the money really went"}</Title>
        </div>
        {!adding && <div className="min-w-0 max-w-[540px] grow basis-96"><Picture scene={SHOWN} turn={-0.42} label="Example map: three senders pay one account, and some of the money goes back to the first sender" /></div>}
      </div>
      <Problem text={problem} />
      <div className="grid gap-5 xl:grid-cols-[3fr_2fr]">
        <section onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}
          className={`flex flex-col gap-4 rounded-md border-2 border-dashed px-6 py-7 sm:px-8 ${over ? "border-gold bg-raised" : "border-edge bg-panel"}`}>
          <h2 className="text-[1.75rem]">Check my payments</h2>
          <p className="max-w-xl text-soft">Use an Excel (.xlsx) or CSV file. It needs the time, who paid, who was paid and how much. A personal bank statement won't work, because it only shows one account.</p>
          <input ref={input} type="file" accept=".csv,.xlsx" className="sr-only" tabIndex={-1} aria-label="Payments file" onChange={e => { const f = e.target.files[0]; e.target.value = ""; if (f) choose(f); }} />
          <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-2"><Button onClick={() => input.current.click()}>Choose my file</Button><span className="hidden text-soft sm:inline">or drag it here</span></div>
        </section>
        <section className="flex flex-col gap-4 rounded-md border border-line px-6 py-7 sm:px-8">
          <h2 className="text-[1.75rem]">{adding ? "Changed your mind?" : "Just show me an example"}</h2>
          <p className="text-soft">{adding ? "Nothing has been added yet." : "Opens 476 made-up payments with one case to look at. You can remove them later."}</p>
          <div className="mt-auto"><Button kind="light" onClick={adding ? cancel : example}>{adding ? "Go back to the cases" : "Open the example"}</Button></div>
        </section>
      </div>
      <p className="text-soft lg:hidden">Your payments stay in this browser tab. Closing it deletes everything. <a className="underline" href="https://github.com/An1ru5h/aml-fraud-detection" target="_blank" rel="noreferrer">How it works</a></p>
    </>
  );
}
