import type { ReactNode } from "react";
import type { CompareChange } from "@/lib/api";

const KIND_BADGE: Record<string, string> = { changed: "warn", added: "ok", removed: "bad", moved: "" };

function Side({ change, side }: { change: CompareChange; side: "old" | "new" }) {
  const unit = change[side];
  if (!unit) return <div className="muted small">{side === "old" ? "Not in the earlier document" : "Not in the later document"}</div>;
  if (change.kind !== "changed") return <div className="redline">{change.kind === "removed" ? <del>{unit.text}</del> : change.kind === "added" ? <ins>{unit.text}</ins> : unit.text}</div>;
  const drop = side === "old" ? "insert" : "delete";
  return (
    <div className="redline">
      {change.segments
        .filter((s) => s.op !== drop)
        .map((s, i) => (
          <span key={i}>
            {i > 0 && " "}
            {s.op === "equal" ? s.text : s.op === "delete" ? <del>{s.text}</del> : <ins>{s.text}</ins>}
          </span>
        ))}
    </div>
  );
}

/** One change, with both texts side by side. `where` can add a link above each text. */
export default function Redline({ change: c, where }: { change: CompareChange; where?: (side: "old" | "new") => ReactNode }) {
  return (
    <div className="panel stack">
      <div className="row">
        <span className={`badge ${KIND_BADGE[c.kind]}`}>{c.kind}</span>
        {c.material.map((m, j) => (
          <span key={j} className="badge bad">{m}</span>
        ))}
      </div>
      <div className="diff-grid">
        {(["old", "new"] as const).map((side) => (
          <div key={side}>
            {where?.(side)}
            <Side change={c} side={side} />
          </div>
        ))}
      </div>
    </div>
  );
}
