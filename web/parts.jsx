const KINDS = {
  main: "min-h-13 px-6 text-lg bg-gold text-gold-ink hover:bg-[#ffd078]",
  light: "min-h-12 px-5 border border-edge text-ink hover:bg-raised",
  small: "min-h-11 px-3.5 border border-edge bg-page text-ink hover:bg-raised",
};
export const buttonClass = kind => `inline-flex items-center justify-center rounded-md font-semibold disabled:opacity-60 ${KINDS[kind]}`;

export function Button({ kind = "main", className = "", ...rest }) {
  return <button type="button" className={`${buttonClass(kind)} ${className}`} {...rest} />;
}

const STEPS = ["Choose payments", "Match columns", "Look at cases"];

const show = el => { if (el) el.parentElement.scrollLeft = el.offsetLeft - el.parentElement.offsetLeft - 8; }; // on a phone the cases are in a row

/** The menu. `go` has a function for each step that can be opened now. `cases` are listed under the last step. */
function Menu({ step, go, cases }) {
  return (
    <nav aria-label="Steps" className="flex flex-col gap-4 bg-deep px-4 py-4 sm:px-6 lg:w-62 lg:shrink-0 lg:gap-8 lg:py-8 print:hidden">
      <strong className="font-title text-xl leading-tight font-bold">Payment investigator</strong>
      <ol className="flex gap-1 lg:flex-col">
        {STEPS.map((name, i) => {
          const here = step === i + 1;
          return (
            <li key={name} className="min-w-0 grow">
              <button type="button" disabled={!here && !go[i]} aria-current={here ? "step" : undefined} onClick={() => !here && go[i]()}
                className={`flex min-h-12 w-full items-center gap-2 rounded-md px-2 text-left leading-tight lg:gap-3.5 lg:px-3 ${here ? "bg-raised font-semibold text-white" : "text-soft enabled:hover:bg-panel enabled:hover:text-ink"}`}>
                <span className={`font-title text-lg lg:w-5 ${here ? "text-gold" : ""}`}>{i + 1}</span><span className="text-sm sm:text-base">{name}</span>
              </button>
            </li>);
        })}
      </ol>
      {cases?.length > 0 && (
        <div role="group" aria-label="Cases" className="-mx-1 flex gap-2 overflow-x-auto p-1 lg:flex-col lg:overflow-visible">
          {cases.map(c => (
            <button type="button" key={c.key} ref={c.here ? show : null} aria-pressed={c.here} onClick={c.open} className={`w-60 shrink-0 rounded-md border px-3.5 py-2.5 text-left lg:w-full ${c.here ? "border-gold bg-panel" : "border-line hover:bg-panel"}`}>
              <strong className="block font-semibold">{c.title}</strong><span className="block truncate text-soft">{c.middle}</span>
              <span className={c.decided ? "text-soft" : "text-gold"}>{c.decided ?? "Waiting for you"}</span>
            </button>))}
        </div>)}
      <p className="mt-auto hidden text-sm text-soft lg:block">Your payments stay in this browser tab. Closing it deletes everything.<br /><a className="mt-3 inline-block underline hover:text-white" href="https://github.com/An1ru5h/aml-fraud-detection" target="_blank" rel="noreferrer">How it works</a></p>
    </nav>
  );
}

export function Page({ children, ...menu }) {
  return <div className="flex min-h-screen flex-col lg:flex-row print:block"><Menu {...menu} /><main className="flex min-w-0 grow flex-col gap-8 px-4 py-8 sm:px-8 lg:px-12 lg:py-10 print:p-0">{children}</main></div>;
}

export function Title({ children, text }) {
  return <header className="max-w-3xl"><h1 className="text-[2.1rem] leading-[1.08] tracking-tight wrap-anywhere sm:text-[2.6rem]">{children}</h1>{text && <p className="mt-3 text-lg wrap-anywhere text-soft">{text}</p>}</header>;
}

export function Problem({ text }) {
  return <div role="alert" className="empty:hidden">{text && <p className="rounded-md bg-bad-panel px-5 py-4 font-semibold text-bad">{text}</p>}</div>;
}
