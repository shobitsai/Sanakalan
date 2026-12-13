"use client";

import { Scale } from "lucide-react";
import { useState } from "react";

import { EditDiff } from "@/features/chat/edit-diffs";
import { CouncilReportButton } from "@/features/workflow/council-report";
import { PlagiarismReportButton } from "@/features/workflow/plagiarism-report";
import { useReviews, useSession } from "@/hooks/use-sessions";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type { Answers, Decision, StageRecord } from "@/types/api";

interface Props {
  decisions: Decision[];
  stages: StageRecord[];
  onDecide: (answers: Answers) => void;
  busy?: boolean;
}

/**
 * What the workflow needs from the user before it continues: plan approval,
 * plagiarism findings (rewrite / cite / keep), the Formatting Agent's
 * questions, accepting open issues, and the final approval.
 * Required decisions must be answered; the rest may be skipped.
 */
/** On the final approval: both reports on the version to approve — the plagiarism check and the council's review. */
function ApprovalReports({ decision }: { decision: Decision }) {
  const { versions } = useSession(decision.session_id);
  const review = useReviews(decision.session_id).find((r) => r.run_id === decision.run_id);  // newest first
  const versionId = decision.context.version_id;
  if (!versionId && !review) return null;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {versionId && <PlagiarismReportButton sessionId={decision.session_id} versionId={versionId} versions={versions} />}
      {review && <CouncilReportButton sessionId={decision.session_id} review={review} versions={versions} />}
    </div>
  );
}

/** A Revision Agent edit as the user reviews it: the word diff, warnings and any reference it adds. */
function ProposedEdit({ decision }: { decision: Decision }) {
  const { part = "", before = "", after = "", reference = "", warnings = "" } = decision.context ?? {};
  return (
    <div className="space-y-1.5">
      <EditDiff
        defaultOpen
        edit={{ title: part ? `In ${part}` : decision.prompt, part, instruction: "", before, after,
                warnings: warnings.split("\n").filter(Boolean) }}
        note="only this part changes, and only if you accept — the version before it stays in the version menu"
      />
      {reference && (
        <p className="rounded-lg border px-3 py-2 text-xs">
          <span className="font-mono text-[10px] text-muted-foreground uppercase">Adds to the references · </span>
          {reference}
        </p>
      )}
    </div>
  );
}

export function DecisionCard({ decisions, stages, onDecide, busy }: Props) {
  const [answers, setAnswers] = useState<Answers>(() =>
    Object.fromEntries(decisions.map((d) => [d.id, d.kind === "text" ? null : d.recommended])),
  );
  const set = (id: string, value: string | null) => setAnswers((previous) => ({ ...previous, [id]: value }));
  const filled = (id: string) => Boolean(answers[id]?.trim());
  const missing = decisions.filter((d) => !d.allow_skip && !filled(d.id)).length;
  const stage = stages.find((s) => s.name === decisions[0]?.stage);

  return (
    <section className="ml-8 rounded-2xl border bg-card p-4">
      <header className="mb-4 flex items-center gap-2 text-sm font-medium">
        <Scale className="size-4" />
        {decisions.length === 1 ? "One decision for you" : `${decisions.length} decisions for you`}
        {stage && <span className="font-mono text-xs font-normal text-muted-foreground">· {stage.title}</span>}
      </header>
      <ol className="space-y-5">
        {decisions.map((decision, index) => (
          <li key={decision.id} className="space-y-2">
            <p className="text-sm">
              {decisions.length > 1 && <span className="mr-2 font-mono text-xs text-muted-foreground">{index + 1}.</span>}
              {decision.prompt}
              {!decision.allow_skip && <span className="ml-1.5 font-mono text-[10px] text-muted-foreground">required</span>}
            </p>
            {decision.reason && (
              <p className="rounded-lg bg-muted px-3 py-2 text-xs whitespace-pre-wrap text-muted-foreground">{decision.reason}</p>
            )}
            {decision.kind === "review_diff" && <ProposedEdit decision={decision} />}
            {decision.key === "approval.final" && <ApprovalReports decision={decision} />}
            {decision.kind === "text" ? (
              <Textarea
                value={answers[decision.id] ?? ""}
                onChange={(event) => set(decision.id, event.target.value)}
                placeholder={decision.placeholder || "Your answer — or leave empty to skip"}
                className="min-h-10 text-sm"
              />
            ) : (
              <div className="flex flex-wrap gap-2">
                {decision.options.map((option) => (
                  <Button
                    key={option.id}
                    type="button"
                    size="sm"
                    title={option.description || undefined}
                    aria-label={option.label}
                    variant={answers[decision.id] === option.id ? "default" : "outline"}
                    onClick={() => set(decision.id, option.id)}
                  >
                    {option.label}
                    {decision.recommended === option.id && <span className="font-mono text-[10px] opacity-70">recommended</span>}
                  </Button>
                ))}
              </div>
            )}
            {decision.kind !== "text" && decision.allow_skip && (
              <button
                type="button"
                onClick={() => set(decision.id, null)}
                className={cn("text-xs text-muted-foreground underline-offset-2 hover:underline", answers[decision.id] === null && "text-foreground")}
              >
                Skip — decide later
              </button>
            )}
          </li>
        ))}
      </ol>
      <footer className="mt-5 flex items-center justify-between gap-2">
        <span className="font-mono text-xs text-muted-foreground">
          {missing > 0 ? `${missing} required answer(s) missing` : "unanswered = skipped"}
        </span>
        <Button disabled={busy || missing > 0} onClick={() => onDecide(answers)}>Continue</Button>
      </footer>
    </section>
  );
}
