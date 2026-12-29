export const number = n => n.toLocaleString("en-AU", { maximumFractionDigits: 2 });
export const count = (n, word) => `${number(n)} ${word}${n === 1 ? "" : "s"}`;
export const plural = text => text.replace(/\b(\d+) (payment|time)\(s\)/g, (_, n, w) => `${n} ${w}${n === "1" ? "" : "s"}`);
export function day(time) {
  const d = new Date(time.replace(" ", "T"));
  return isNaN(d) ? time : d.toLocaleString("en-AU", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
}
/** Keeps both ends: long names often differ only at the end. */
export const short = name => (name.length > 22 ? `${name.slice(0, 11).trimEnd()}…${name.slice(-9).trimStart()}` : name);
