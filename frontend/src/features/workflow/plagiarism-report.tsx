"use client";

import { CircleAlert, CircleCheck, CircleMinus, ExternalLink, ScanSearch } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { usePlagiarismCheck } from "@/hooks/use-sessions";
import { cn } from "@/lib/utils";
import type { DocumentVersion, LedgerEntry } from "@/types/api";

/** What final validation and the baseline save with each plagiarism check (the ledger entry's details). */
interface FlaggedPassage {
  id: string;
  part: string;
  text: string;
  source_title?: string;
  source_url?: string | null;
  source_text?: string;
  score?: number;
  method?: string;
  label?: string;
}

interface CheckedSource {
  title: string;
  url?: string | null;
  score: number;
  flagged: boolean;
  verdict?: string | null;
  reasoning?: string | null;
  full_text_checked?: boolean;
}

interface PlagiarismDetails {
  available?: boolean;
  verdict?: string;
  plagiarism_percent?: number | null;
  similarity_index?: number | null;
  sentences_checked?: number | null;
  flagged?: FlaggedPassage[];
  sources?: CheckedSource[];
  sources_searched?: Record<string, number>;
  limitations?: string[];
  checked_parts?: string[];
  reused_from_number?: number;
  earlier_sources?: string[];
}

const METHOD: Record<string, string> = {
  exact: "copied word for word",
  near_exact: "copied with small changes",
  paraphrase: "reworded",
  idea: "same idea",
};
const LABEL: Record<string, string> = { uncited: "not cited", cited_too_close: "cited, but too close to the source" };
const SEARCH: Record<string, string> = { semantic_scholar: "Semantic Scholar", web: "web search", web_agent: "web agent" };

function percent(value: number | null | undefined, scale = 1): string {
  return value === null || value === undefined ? "—" : `${Number((value * scale).toFixed(1))}%`;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{title}</h3>
      {children}
    </section>
  );
}

function SourceLink({ title, url }: { title: string; url?: string | null }) {
  if (!url) return <span>{title}</span>;
  return (
    <a href={url} target="_blank" rel="noreferrer" className="inline-flex items-start gap-1 underline-offset-2 hover:underline">
      {title}
      <ExternalLink className="mt-0.5 size-3 shrink-0" />
    </a>
  );
}

function Status({ entry }: { entry: LedgerEntry }) {
  const { icon: Icon, text } = {
    passed: { icon: CircleCheck, text: "Passed — no passage needs your decision" },
    failed: { icon: CircleAlert, text: "Needs your decision" },
    skipped: { icon: CircleMinus, text: "Not run" },
  }[entry.status];
  return (
    <p className={cn("flex items-center gap-1.5 text-sm font-medium", entry.status === "failed" && "text-destructive")}>
      <Icon className="size-4" /> {text}
    </p>
  );
}

function ReportBody({ entry }: { entry: LedgerEntry }) {
  const d = entry.details as PlagiarismDetails;
  const flagged = d.flagged ?? [];
  const sources = d.sources ?? [];
  const searched = Object.entries(d.sources_searched ?? {});
  return (
    <div className="space-y-5">
      <div className="space-y-2">
        <Status entry={entry} />
        <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {[
            ["Plagiarism estimate", percent(d.plagiarism_percent)],
            ["Text matching a source", percent(d.similarity_index, 100)],
            ["Sentences compared", d.sentences_checked ?? "—"],
            ["Sources compared", sources.length || "—"],
          ].map(([label, value]) => (
            <div key={label as string} className="rounded-lg border px-3 py-2">
              <dt className="text-[11px] text-muted-foreground">{label}</dt>
              <dd className="font-mono text-sm">{value}</dd>
            </div>
          ))}
        </dl>
      </div>

      {d.checked_parts && (
        <p className="text-xs text-muted-foreground">
          A re-check: only the {d.checked_parts.length} part(s) whose wording changed since V{d.reused_from_number} were
          searched again{d.earlier_sources?.length
            ? `, and compared directly with the source(s) flagged before: ${d.earlier_sources.join("; ")}.`
            : "."}
        </p>
      )}

      {(d.verdict || entry.summary) && (
        <Section title="Verdict">
          {/* checks saved before the verdict was kept separately have it inside the summary */}
          <p className="text-sm">{d.verdict || entry.summary}</p>
        </Section>
      )}

      <Section title={`Flagged passages (${flagged.length})`}>
        {flagged.length === 0 ? (
          <p className="text-sm text-muted-foreground">None — no passage of the paper is too close to a source.</p>
        ) : (
          <ul className="space-y-3">
            {flagged.map((f) => (
              <li key={f.id} className="space-y-2 rounded-lg border p-3">
                <p className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
                  <span className="font-medium text-foreground">{f.part}</span>
                  {f.method && <span>· {METHOD[f.method] ?? f.method}</span>}
                  {f.score !== undefined && <span className="font-mono">· {Math.round(f.score * 100)}% similar</span>}
                  {f.label && <span>· {LABEL[f.label] ?? f.label}</span>}
                </p>
                <div className="grid gap-2 sm:grid-cols-2">
                  <blockquote className="rounded-md bg-muted/50 p-2 text-xs">
                    <span className="mb-1 block text-[10px] text-muted-foreground uppercase">Your paper</span>
                    {f.text}
                  </blockquote>
                  <blockquote className="rounded-md bg-muted/50 p-2 text-xs">
                    <span className="mb-1 block text-[10px] text-muted-foreground uppercase">
                      {f.source_title ? <SourceLink title={f.source_title} url={f.source_url} /> : "Source"}
                    </span>
                    {f.source_text || "—"}
                  </blockquote>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>

      {sources.length > 0 && (
        <Section title={`Sources compared (${sources.length})`}>
          <ul className="divide-y">
            {sources.map((s) => (
              <li key={`${s.title}-${s.url}`} className="space-y-0.5 py-2">
                <p className="flex items-start justify-between gap-3 text-sm">
                  <SourceLink title={s.title} url={s.url} />
                  <span className="shrink-0 font-mono text-xs text-muted-foreground">
                    {s.flagged ? "flagged · " : ""}{s.verdict ? `${s.verdict.replace("_", " ")} · ` : ""}
                    {Math.round(s.score * 100)}%
                  </span>
                </p>
                {s.reasoning && <p className="text-xs text-muted-foreground">{s.reasoning}</p>}
                {s.full_text_checked === false && (
                  <p className="text-[11px] text-muted-foreground">Only its abstract or snippets could be compared.</p>
                )}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {searched.length > 0 && (
        <Section title="Searched">
          <p className="text-sm">
            {searched.map(([lane, n]) => `${SEARCH[lane] ?? lane}: ${n} candidate(s)`).join(" · ")}
          </p>
        </Section>
      )}

      {(d.limitations?.length ?? 0) > 0 && (
        <Section title="Not covered">
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
            {d.limitations!.map((l) => <li key={l}>{l}</li>)}
          </ul>
        </Section>
      )}

      <p className="font-mono text-[10px] text-muted-foreground">
        Checked {new Date(entry.created_at).toLocaleString()}
      </p>
    </div>
  );
}

/** The button label's score: the estimate, or "not run". */
function label(entry: LedgerEntry): string {
  if (entry.status === "skipped") return "not run";
  const d = entry.details as PlagiarismDetails;
  const n = d.flagged?.length ?? 0;
  const estimate = d.plagiarism_percent ?? (d.similarity_index !== null && d.similarity_index !== undefined
    ? d.similarity_index * 100 : null);
  return [estimate !== null ? `${Number(estimate.toFixed(1))}%` : "", n ? `${n} flagged` : ""].filter(Boolean).join(" · ")
    || (entry.status === "passed" ? "passed" : "");
}

/** A button that opens the plagiarism check of one version (shown on the stage that ran it). */
export function PlagiarismReportButton({ sessionId, versionId, versions }: {
  sessionId: string;
  versionId: string;
  versions: DocumentVersion[];
}) {
  const [open, setOpen] = useState(false);
  const entry = usePlagiarismCheck(sessionId, versionId);
  if (!entry) return null;
  const version = versions.find((v) => v.id === versionId);
  return (
    <>
      <Button size="xs" variant="outline" className="gap-1" onClick={() => setOpen(true)}>
        <ScanSearch className="size-3" />
        Plagiarism report{label(entry) ? ` · ${label(entry)}` : ""}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 pr-8">
              <ScanSearch className="size-4" /> Plagiarism report{version ? ` · V${version.number}` : ""}
            </DialogTitle>
            <DialogDescription>
              Searches Semantic Scholar and the web for close sources, then compares your paper with them sentence
              by sentence.
            </DialogDescription>
          </DialogHeader>
          <ReportBody entry={entry} />
        </DialogContent>
      </Dialog>
    </>
  );
}
