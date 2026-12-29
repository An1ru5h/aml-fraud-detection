import { useMemo, useState } from "react";
import { MoneyMap } from "./map.jsx";
import { Button, Problem, Title } from "./parts.jsx";
import { makeStory } from "./story.js";
import { count, day, plural } from "./words.js";

export const CHOICES = { escalate: ["Escalate: someone must look into it", "Escalated"], ask: ["Ask for more information", "Waiting for information"], close: ["Close: there is an ordinary explanation", "Closed"] };
export const caseKey = c => `${c.id}/${c.payments_total}`; // new payments in a case mean it has to be decided again
const facts = (c, points) => c.facts.filter(f => f.points_to === points).map(f => plural(f.fact));

function Decision({ made, decide }) {
  const [open, setOpen] = useState(false), [choice, setChoice] = useState(made?.choice ?? ""), [why, setWhy] = useState(made?.why ?? ""), [problem, setProblem] = useState("");
  if (made && !open) return (
    <div role="status" className="rounded-md bg-raised px-5 py-4">
      <strong className="text-lg font-semibold">{CHOICES[made.choice][1]}</strong>
      <p className="mt-1 mb-3 whitespace-pre-line wrap-anywhere text-soft">{made.why}</p>
      <Button kind="light" onClick={() => setOpen(true)}>Change it</Button>
      <p className="mt-3 text-soft">Kept until you close this tab. Use "Print or save as PDF" to keep it.</p>
    </div>
  );
  if (!open) return <Button className="w-full" onClick={() => setOpen(true)}>Decide what to do</Button>;
  const save = () => {
    if (!choice) return setProblem("Choose one of the three first.");
    if (!why.trim()) return setProblem("Write why, so others can follow your decision.");
    decide({ choice, why: why.trim(), when: new Date().toISOString() });
    setOpen(false);
  };
  return (
    <fieldset className="rounded-md bg-raised px-5 pt-4 pb-5">
      <legend className="float-left mb-3 w-full text-lg font-semibold">What should happen?</legend>
      <div className="clear-both flex flex-col gap-3">
        {Object.entries(CHOICES).map(([id, [name]]) => (
          <label key={id} className={`flex min-h-12 cursor-pointer items-center gap-3 rounded-md border-2 bg-page px-3.5 py-2 ${choice === id ? "border-gold" : "border-line"}`}>
            <input type="radio" name="choice" className="size-5 shrink-0 accent-gold" checked={choice === id} onChange={() => { setChoice(id); setProblem(""); }} />{name}
          </label>
        ))}
        <label className="flex flex-col gap-1.5">Why?
          <textarea rows="3" value={why} onChange={e => { setWhy(e.target.value); setProblem(""); }} className="rounded-md border border-edge bg-deep px-3 py-2.5" />
        </label>
        <p role="alert" className="min-h-6 font-semibold text-bad">{problem}</p>
        <Button onClick={save}>Save my decision</Button>
      </div>
    </fieldset>
  );
}

function Payments({ c }) {
  return (
    <>
      <div className="overflow-x-auto print:overflow-visible"><table className="w-full text-left tabular-nums">
        <thead><tr>{["When", "Who paid", "Who was paid", "Amount", "Payment"].map((h, i) => <th key={h} scope="col" className={`border-b border-edge py-2 pr-5 font-medium text-soft ${i === 3 ? "text-right" : ""}`}>{h}</th>)}</tr></thead>
        <tbody>{c.payments.map(p => (
          <tr key={p.id} className="*:border-b *:border-line *:py-2.5 *:pr-5">
            <td className="whitespace-nowrap">{day(p.time)}</td><td>{p.from}</td><td>{p.to}</td><td className="text-right whitespace-nowrap">{p.paid}</td>
            <td>{p.id}{p.has_alert && <strong className="ml-2 font-semibold text-gold">flagged</strong>}</td>
          </tr>))}</tbody>
      </table></div>
      {c.payments_total > c.payments.length && <p className="mt-3 text-soft">Showing the first {c.payments.length} of {c.payments_total}. The map shows these too.</p>}
    </>
  );
}

const List = ({ items }) => <ul className="flex list-disc flex-col gap-2 pl-5">{items.map(t => <li key={t}>{t}</li>)}</ul>;

function Findings({ c }) {
  const bad = facts(c, "suspicious"), fine = facts(c, "ordinary");
  return (
    <div className="grid gap-x-12 gap-y-7 md:grid-cols-2 print:block print:space-y-4">
      <section className="flex flex-col gap-3">
        <h2 className="text-2xl">What happened</h2>
        {c.reasons.length > 0 && <p>Your system flagged it: {c.reasons.join("; ")}.</p>}
        {bad.length ? <List items={bad} /> : <p>The checks found no suspicious pattern of their own here.</p>}
      </section>
      <section className="flex flex-col gap-3">
        <h2 className="text-2xl">Could it be innocent?</h2>
        {fine.length ? <List items={fine} /> : <p>The checks didn't find an ordinary explanation. They only know two: a regular payment, and a payroll.</p>}
        <h3 className="mt-3 text-xl">What to do next</h3>
        <List items={["Ask what the payments were for, and for an invoice or contract that shows it.", "Find out who is behind the accounts, and whether they are connected.", "If you still can't explain it, take it to the person responsible for compliance. Don't accuse anyone based on this page."]} />
      </section>
    </div>
  );
}

function Case({ c, made, decide }) {
  const story = useMemo(() => makeStory(c.payments), [c]), [list, setList] = useState(false);
  return (
    <div className="flex flex-col gap-9 print:hidden">
      <Title text={c.kinds.length > 1 && `Also: ${c.kinds.slice(1).map(k => k[0].toLowerCase() + k.slice(1)).join("; ")}.`}>
        {c.kinds[0] === "Money went in a circle" && story.back.size === 1 ? `The money came back to ${[...story.back][0]}` : c.title}</Title>
      <div className="flex flex-col gap-8 xl:flex-row xl:items-start">
        <section aria-label="Map of the money" className="flex min-w-0 grow flex-col gap-5 rounded-md bg-deep px-4 pt-4 pb-5 sm:px-6"><MoneyMap payments={c.payments} story={story} /></section>
        <aside className="flex flex-col gap-6 xl:w-[310px] xl:shrink-0">
          {story.sums.length > 0 && <dl className="flex flex-col">{story.sums.map(s => <div key={s.name} className="border-b border-line py-3 first:pt-0"><dt className="wrap-anywhere text-soft">{s.name}</dt><dd className={`font-title text-[1.6rem] leading-tight font-semibold tabular-nums ${s.key ? "text-gold" : ""}`}>{s.value}</dd></div>)}</dl>}
          <Decision made={made} decide={decide} />
          <p className="text-soft">Found by simple checks. A lead, not proof. Only a person can close a case.</p>
        </aside>
      </div>
      <Findings c={c} />
      <section className="flex flex-col items-start gap-3">
        <Button kind="light" aria-expanded={list} onClick={() => setList(!list)}>{list ? "Hide the payments" : c.payments.length === 1 ? "Show the payment" : `Show all ${c.payments.length} payments`}</Button>
        {list && <div className="w-full"><Payments c={c} /></div>}
      </section>
    </div>
  );
}

function Report({ cases, decisions, state }) { // only on paper: every case, with what was decided
  return (
    <div className="hidden print:block">
      <h1 className="text-3xl">Payment investigator</h1>
      <p>{count(state.payments, "payment")} checked, up to {day(state.records_end)}. {count(cases.length, "case")}. These are leads, not proof.</p>
      {cases.map(c => { const made = decisions[caseKey(c)]; return (
        <article key={caseKey(c)} className="mt-8 border-t border-edge pt-4">
          <h2 className="mb-2 text-2xl">{c.title} ({c.id})</h2>
          <p className="mb-3"><strong>{made ? `${CHOICES[made.choice][1]}, ${new Date(made.when).toLocaleString("en-AU")}` : "Not decided yet"}</strong>{made && <><br />{made.why}</>}</p>
          <Findings c={c} /><h3 className="mt-4 text-xl">The payments, in order</h3><Payments c={c} />
        </article>); })}
    </div>
  );
}

export function Cases({ cases, c, decisions, decide, state, notes, problem, add, clear }) {
  const [sure, setSure] = useState(false), key = c && caseKey(c);
  return (
    <>
      {(state.example || notes || problem) && <div className="flex flex-col gap-3 print:hidden">
        {state.example && <p className="rounded-md bg-panel px-5 py-3">You are looking at made-up example payments. <button type="button" className="font-semibold text-gold underline" onClick={clear}>Clear them and use my own file</button></p>}
        {notes && <p role="status">{notes}</p>}<Problem text={problem} /></div>}
      {c ? <Case key={key} c={c} made={decisions[key]} decide={decide} /> : (
        <div className="flex flex-col items-start gap-6 print:hidden">
          <Title text="This only looks for a few simple patterns, so it doesn't mean the payments are safe.">Nothing suspicious was found</Title>
          <Button onClick={add}>Add more payments</Button>
        </div>
      )}
      <footer className="mt-auto flex flex-wrap items-center justify-between gap-4 border-t border-line pt-6 print:hidden">
        <p className="text-soft">{count(state.payments, "payment")} checked, up to {day(state.records_end)}.</p>
        <div className="flex flex-wrap gap-3">
          {cases.length > 0 && <Button kind="light" onClick={() => print()}>Print or save as PDF</Button>}
          <Button kind="light" onBlur={() => setSure(false)} onClick={() => (sure ? clear() : setSure(true))}>{sure ? "Click again to delete everything" : "Delete all payments"}</Button>
        </div>
      </footer>
      <Report cases={cases} decisions={decisions} state={state} />
    </>
  );
}
