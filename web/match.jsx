import { useState } from "react";
import { Button, Problem, Top } from "./parts.jsx";
import { count } from "./words.js";

const FIELDS = [["time", "Date and time"], ["amount", "Amount"], ["sender", "Who paid"], ["receiver", "Who was paid"], ["currency", "Currency"], ["id", "Payment number or id"]];
const CURRENCIES = ["AUD", "USD", "EUR", "GBP", "INR", "NZD", "SGD", "CAD", "JPY"];
const ONE_ACCOUNT = " If your file only shows one account, like a personal bank statement, it can't be checked: the patterns are about money moving between accounts.";

export function Match({ file, name, before, load, cancel, problem }) {
  const [picked, setPicked] = useState(() => before?.picked ?? Object.fromEntries(FIELDS.map(([f]) => [f, file.guess[f] ? "c:" + file.guess[f] : ""])));
  const [dates, setDates] = useState(before?.dates ?? ""), [missing, setMissing] = useState("");
  const set = (field, value) => { setPicked({ ...picked, [field]: value }); setMissing(""); };

  function go() {
    const empty = FIELDS.toSorted((a, b) => /er$/.test(b[0]) - /er$/.test(a[0])).find(([f]) => !picked[f]);
    if (empty) return setMissing(`Choose the column for "${empty[1]}".` + (/er$/.test(empty[0]) ? ONE_ACCOUNT : ""));
    if (file.dates_unclear && !dates) return setMissing("Choose how the dates are written, so that 03/04 isn't read as the wrong month.");
    const columns = Object.fromEntries(FIELDS.filter(([f]) => picked[f].startsWith("c:")).map(([f]) => [f, picked[f].slice(2)]));
    load({ file: file.file, columns, currency: picked.currency.startsWith("all:") ? picked.currency.slice(4) : null, no_ids: picked.id === "none", dates: dates || null }, { picked, dates });
  }

  const box = need => `mt-1.5 min-h-12 w-full rounded-[10px] bg-white px-3 font-normal ${need ? "border-2 border-link" : "border border-edge"}`;
  return (
    <>
      <Top>
        <div className="mx-auto max-w-[1320px] px-5 pt-4 pb-9 sm:px-10">
          <h1 className="text-[2.5rem]">Is this right?</h1>
          <p className="mt-2 max-w-3xl text-lg wrap-anywhere text-night-soft">{name} has {count(file.rows, "payment")}. Check that each box shows the right column from your file.</p>
        </div>
      </Top>
      <main className="mx-auto flex max-w-[1320px] flex-col gap-8 px-5 py-8 sm:px-10">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {FIELDS.map(([field, title]) => (
            <label key={field} className="font-semibold">{title}
              <select className={box(!picked[field])} value={picked[field]} onChange={e => set(field, e.target.value)}>
                <option value="">Choose a column</option>
                {file.columns.map(c => <option key={c} value={"c:" + c}>{c}</option>)}
                {field === "id" && <option value="none">My file doesn't have one</option>}
                {field === "currency" && CURRENCIES.map(c => <option key={c} value={"all:" + c}>Every payment is in {c}</option>)}
              </select>
            </label>
          ))}
          <label className="font-semibold">How are dates written?
            <select className={box(file.dates_unclear && !dates)} value={dates} onChange={e => { setDates(e.target.value); setMissing(""); }}>
              <option value="">{file.dates_unclear ? "Choose one" : "Work it out"}</option>
              <option value="day-first">Day first, like 31/12/2026</option>
              <option value="month-first">Month first, like 12/31/2026</option>
            </select>
          </label>
        </div>
        <section>
          <h2 className="text-2xl">First rows</h2>
          <div className="mt-2 overflow-x-auto"><table className="w-full text-left tabular-nums">
            <thead><tr>{file.columns.map(c => <th key={c} scope="col" className="border-b border-edge py-2 pr-4 font-medium whitespace-nowrap text-soft">{c}</th>)}</tr></thead>
            <tbody>{file.first_rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className="border-b border-line py-2.5 pr-4 whitespace-nowrap">{v}</td>)}</tr>)}</tbody>
          </table></div>
        </section>
        <Problem text={missing || problem} />
        <div className="flex flex-wrap gap-3"><Button onClick={go}>Check these payments</Button><Button kind="light" onClick={cancel}>Choose another file</Button></div>
      </main>
    </>
  );
}
