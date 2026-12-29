import { useRef, useState } from "react";
import { Picture } from "./map.jsx";
import { Button, Problem, Top } from "./parts.jsx";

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
      <Top floor>
        <div className="mx-auto flex max-w-[1320px] flex-wrap items-center justify-between gap-x-12 gap-y-6 overflow-hidden px-5 pt-4 pb-9 sm:px-10">
          <div className="max-w-xl grow basis-80">
            <h1 className="text-[2.6rem] leading-[1.05] font-bold tracking-tight sm:text-[3.25rem]">{adding ? "Add more payments" : "See where the money really went"}</h1>
            <p className="mt-4 text-lg text-night-soft">{adding ? "They are checked together with the ones you already added. A payment that is already here isn't counted twice." : "Add your payments. You get a map of anything that looks unusual, and you decide what it means."}</p>
          </div>
          {!adding && <div className="min-w-0 max-w-[600px] grow basis-96"><Picture scene={SHOWN} turn={-0.42} label="Example map: three senders pay one account, and some of the money goes back to the first sender" /></div>}
        </div>
      </Top>
      <main className="mx-auto flex max-w-[1320px] flex-col gap-8 px-5 py-8 sm:px-10">
        <Problem text={problem} />
        <div className="grid gap-5 md:grid-cols-2">
          <section onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}
            className={`flex flex-col gap-4 rounded-[10px] border-2 border-link px-7 py-7 ${over ? "bg-[#d9dcfa]" : "bg-white"}`}>
            <h2 className="text-[1.75rem]">Check my payments</h2>
            <p className="text-soft">Use an Excel (.xlsx) or CSV file. It needs the time, who paid, who was paid and how much. A personal bank statement won't work, because it only shows one account.</p>
            <input ref={input} type="file" accept=".csv,.xlsx" className="sr-only" tabIndex={-1} aria-label="Payments file" onChange={e => { const f = e.target.files[0]; e.target.value = ""; if (f) choose(f); }} />
            <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-2"><Button onClick={() => input.current.click()}>Choose my file</Button><span className="hidden text-soft sm:inline">or drag it here</span></div>
          </section>
          {adding ? (
            <section className="flex flex-col gap-4 rounded-[10px] bg-white px-7 py-7">
              <h2 className="text-[1.75rem]">Changed your mind?</h2>
              <p className="text-soft">Nothing has been added yet.</p>
              <div className="mt-auto"><Button kind="light" onClick={cancel}>Go back to the cases</Button></div>
            </section>
          ) : (
            <section className="flex flex-col gap-4 rounded-[10px] bg-white px-7 py-7">
              <h2 className="text-[1.75rem]">Just show me an example</h2>
              <p className="text-soft">Opens 476 made-up payments with one case to look at. You can remove them later.</p>
              <div className="mt-auto"><Button onClick={example}>Open the example</Button></div>
            </section>
          )}
        </div>
        <p className="text-soft">Your payments stay on this computer. The checking happens inside this browser tab, and closing the tab deletes everything.</p>
      </main>
    </>
  );
}
