"use client";

import ResearchPanel from "@/components/ResearchPanel";

export default function ResearchPage() {
  return (
    <div className="stack">
      <div>
        <h1>Legal research</h1>
        <div className="muted">
          Searches a curated, source-registered corpus of official legal materials. Every passage shows its citation, court, date, version and
          locator. Open a matter&apos;s Research tab to combine law with that matter&apos;s documents.
        </div>
      </div>
      <ResearchPanel matterId={null} />
    </div>
  );
}
