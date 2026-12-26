"use client";

import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import AskTab from "@/components/matter/AskTab";
import ChronologyTab from "@/components/matter/ChronologyTab";
import DocumentsTab from "@/components/matter/DocumentsTab";
import DraftingTab from "@/components/matter/DraftingTab";
import EvidenceTab from "@/components/matter/EvidenceTab";
import OverviewTab from "@/components/matter/OverviewTab";
import PlansTab from "@/components/matter/PlansTab";
import ResearchTab from "@/components/matter/ResearchTab";
import TasksTab from "@/components/matter/TasksTab";
import { api, download, type Matter } from "@/lib/api";

const TABS = ["Documents", "Ask", "Assistant", "Chronology", "Evidence", "Drafting", "Research", "Diary", "Overview & sharing"] as const;
type Tab = (typeof TABS)[number];

export default function MatterPage() {
  const { id } = useParams<{ id: string }>();
  const [matter, setMatter] = useState<Matter | null>(null);
  const [tab, setTab] = useState<Tab>("Documents");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const wanted = new URLSearchParams(window.location.search).get("tab");
    if (wanted && (TABS as readonly string[]).includes(wanted)) setTab(wanted as Tab);
  }, []);

  const load = useCallback(() => {
    api<Matter>(`/matters/${id}`).then(setMatter).catch((e) => setError(e.message));
  }, [id]);
  useEffect(load, [load]);

  if (error) return <div className="error">{error}</div>;
  if (!matter) return <div className="muted">Loading…</div>;
  const canEdit = matter.permission === "edit" || matter.permission === "owner";

  return (
    <div>
      <div className="row">
        <div className="grow">
          <h1>{matter.title}</h1>
          <div className="muted">
            {[matter.court, matter.case_number, matter.practice_area].filter(Boolean).join(" · ") || "No court details yet"}
            {" · "}
            <span className="badge">{matter.status}</span> <span className="badge">{matter.permission} access</span>
          </div>
        </div>
        <button className="secondary" onClick={() => download(`/matters/${id}/export`, `${matter.title}.zip`)}>
          Export matter
        </button>
      </div>
      <div className="tabs">
        {TABS.map((t) => (
          <button key={t} className={t === tab ? "active" : ""} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </div>
      {tab === "Documents" && <DocumentsTab matterId={id} canEdit={canEdit} />}
      {tab === "Ask" && <AskTab matterId={id} />}
      {tab === "Assistant" && <PlansTab matterId={id} canEdit={canEdit} />}
      {tab === "Chronology" && <ChronologyTab matterId={id} canEdit={canEdit} />}
      {tab === "Evidence" && <EvidenceTab matterId={id} canEdit={canEdit} />}
      {tab === "Drafting" && <DraftingTab matterId={id} canEdit={canEdit} />}
      {tab === "Research" && <ResearchTab matterId={id} />}
      {tab === "Diary" && <TasksTab matterId={id} canEdit={canEdit} />}
      {tab === "Overview & sharing" && <OverviewTab matter={matter} onChange={load} />}
    </div>
  );
}
