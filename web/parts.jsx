const KINDS = {
  main: "min-h-13 px-6 text-lg bg-gold text-gold-ink hover:bg-[#ffdf6b]",
  light: "min-h-12 px-5 border border-edge text-ink hover:bg-white",
  night: "min-h-11 px-3.5 border border-night-line bg-night text-page hover:bg-night-raised",
};
export const buttonClass = kind => `inline-flex items-center justify-center rounded-[10px] font-semibold disabled:cursor-default disabled:opacity-60 ${KINDS[kind]}`;

export function Button({ kind = "main", className = "", ...rest }) {
  return <button type="button" className={`${buttonClass(kind)} ${className}`} {...rest} />;
}

export function Top({ children, floor }) {
  return (
    <header className={`on-night bg-night text-page print:hidden ${floor ? "floor" : ""}`}>
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-5 py-4 sm:px-10">
        <strong className="font-title text-xl font-bold">Payment investigator</strong>
        <a className="text-night-soft underline hover:text-white" href="https://github.com/An1ru5h/aml-fraud-detection" target="_blank" rel="noreferrer">How it works</a>
      </div>
      {children}
    </header>
  );
}

export function Problem({ text }) {
  return <div role="alert" className="empty:hidden">{text && <p className="rounded-[10px] bg-bad-soft px-5 py-4 font-semibold text-bad">{text}</p>}</div>;
}
