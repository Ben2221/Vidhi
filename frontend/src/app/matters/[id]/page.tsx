"use client";

import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import Loading from "@/components/Loading";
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

  /** The address keeps the open tab, so that Back and a reload return to it. */
  function show(t: Tab) {
    setTab(t);
    window.history.replaceState(null, "", `?tab=${encodeURIComponent(t)}`);
  }

  const load = useCallback(() => {
    api<Matter>(`/matters/${id}`).then(setMatter).catch((e) => setError(e.message));
  }, [id]);
  useEffect(load, [load]);

  if (error) return <div className="error">{error}</div>;
  if (!matter) return <Loading />;
  const docket = ([
    ["Court", matter.court],
    ["Case number", matter.case_number],
    ["CNR", matter.cnr],
    ["Practice area", matter.practice_area],
    ["Status", matter.status[0].toUpperCase() + matter.status.slice(1)],
    ["Your access", matter.permission === "owner" ? "Owner" : `Can ${matter.permission}`],
  ] as const).filter(([, value]) => value);
  const canEdit = matter.permission === "edit" || matter.permission === "owner";

  return (
    <div>
      <header className="cover">
      <div className="row">
        <h1 className="grow">{matter.title}</h1>
        <button className="secondary" onClick={() => download(`/matters/${id}/export`, `${matter.title}.zip`)}>
          Export matter
        </button>
      </div>
      <dl className="docket">
        {docket.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
      </dl>
      <nav className="tabs" aria-label="Sections of this matter">
        {TABS.map((t) => (
          <button key={t} className={t === tab ? "active" : ""} aria-current={t === tab ? "true" : undefined} onClick={() => show(t)}>
            {t}
          </button>
        ))}
      </nav>
      </header>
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
