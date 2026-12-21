/** Highlight a quote (whitespace/case-insensitive) or, failing that, individual query words. */
export default function Highlight({ text, query }: { text: string; query: string }) {
  if (!query.trim()) return <>{text}</>;
  const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const phrase = query.trim().split(/\s+/).map(esc).join("\\s+");
  let re = new RegExp(`(${phrase})`, "gi");
  if (!re.test(text)) {
    const words = query
      .toLowerCase()
      .split(/[^a-z0-9\u0900-\u097f]+/)
      .filter((w) => w.length > 3);
    if (!words.length) return <>{text}</>;
    re = new RegExp(`(${words.map(esc).join("|")})`, "gi");
  }
  re.lastIndex = 0;
  const parts = text.split(re);
  return (
    <>
      {parts.map((p, i) => (i % 2 === 1 ? <mark key={i}>{p}</mark> : <span key={i}>{p}</span>))}
    </>
  );
}
