"use client";

import { CircleAlert, CircleCheck, CircleX, Gavel, LoaderCircle, Quote } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useReview } from "@/hooks/use-sessions";
import { cn } from "@/lib/utils";
import type { CouncilIssue, CriterionResult, DocumentVersion, ReviewReport, ReviewSummary } from "@/types/api";

const STATUS_NOTE: Record<string, string> = { ok: "", no_cross_review: " · no cross-review", failed: " · did not answer" };

function Scores({ criterion }: { criterion: CriterionResult }) {
  return (
    <span className="font-mono text-[11px] text-muted-foreground">
      {Object.entries(criterion.scores).map(([letter, score]) => {
        const before = criterion.initial_scores[letter];
        return (
          <span key={letter} className="mr-2" title={criterion.rationales[letter]}>
            {letter}:{before !== undefined && before !== score ? `${before}→` : ""}{score}
          </span>
        );
      })}
    </span>
  );
}

function CriterionRow({ criterion, passScore }: { criterion: CriterionResult; passScore: number }) {
  if (criterion.assessed_by !== "council") {
    const Icon = criterion.passed === null ? CircleAlert : criterion.passed ? CircleCheck : CircleX;
    return (
      <li className="grid grid-cols-[11rem_1fr] items-start gap-3 py-1.5">
        <span className="text-xs">{criterion.name}</span>
        <span className="flex items-start gap-1.5 text-xs text-muted-foreground">
          <Icon className="mt-0.5 size-3.5 shrink-0" />
          {criterion.note || (criterion.passed ? "The formatting checks passed." : "The formatting checks failed.")}
        </span>
      </li>
    );
  }
  const score = criterion.score;
  return (
    <li className="grid grid-cols-[11rem_1fr] items-center gap-3 py-1.5">
      <span className={cn("text-xs", criterion.passed === false && "font-medium")}>{criterion.name}</span>
      <span className="flex min-w-0 items-center gap-3">
        <span className="relative h-1.5 w-32 shrink-0 rounded-full bg-muted">
          {score !== null && (
            <span className={cn("absolute inset-y-0 left-0 rounded-full",
                                criterion.passed ? "bg-foreground/60" : "bg-destructive")}
                  style={{ width: `${(score / 5) * 100}%` }} />
          )}
          <span className="absolute -top-0.5 h-2.5 w-px bg-foreground/40" style={{ left: `${(passScore / 5) * 100}%` }} />
        </span>
        <span className="w-8 font-mono text-xs">{score === null ? "—" : score.toFixed(1)}</span>
        <Scores criterion={criterion} />
      </span>
    </li>
  );
}

function IssueItem({ issue }: { issue: CouncilIssue }) {
  const support = [
    `raised by ${issue.raised_by.join(", ")}`,
    issue.confirmed_by.length ? `confirmed by ${issue.confirmed_by.join(", ")}` : "",
    issue.rejected_by.length ? `disputed by ${issue.rejected_by.join(", ")}` : "",
  ].filter(Boolean).join(" · ");
  return (
    <li className="space-y-1 rounded-lg border px-3 py-2">
      <p className="text-xs">
        <span className="mr-1.5 rounded border px-1 font-mono text-[10px] text-muted-foreground">{issue.section}</span>
        {issue.problem}
      </p>
      {issue.evidence && (
        <p className="flex gap-1.5 text-xs text-muted-foreground">
          <Quote className="mt-0.5 size-3 shrink-0" />
          <span className="italic">{issue.evidence}</span>
          {!issue.evidence_found && <span className="shrink-0 not-italic">(not found in the paper)</span>}
        </p>
      )}
      <p className="text-xs"><span className="text-muted-foreground">Suggestion: </span>{issue.suggestion}</p>
      <p className="font-mono text-[10px] text-muted-foreground">{issue.id} · {issue.criterion} · {support}</p>
    </li>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{title}</h3>
      {children}
    </section>
  );
}

function ReportBody({ report }: { report: ReviewReport }) {
  if (!report.available) {
    return <p className="text-sm text-muted-foreground">{report.limitations.join(" ")}</p>;
  }
  const major = report.issues.filter((i) => i.severity === "major");
  const minor = report.issues.filter((i) => i.severity === "minor");
  return (
    <div className="space-y-5">
      {report.summary && <p className="text-sm leading-relaxed">{report.summary}</p>}

      <Section title={`Criteria · pass mark ${report.pass_score}`}>
        <ul className="divide-y">
          {report.criteria.map((c) => <CriterionRow key={c.id} criterion={c} passScore={report.pass_score} />)}
        </ul>
      </Section>

      {report.disagreements.length > 0 && (
        <Section title="Where the reviewers disagree">
          <ul className="space-y-1.5">
            {report.disagreements.map((d) => (
              <li key={d.criterion} className="text-xs">
                <span className="font-medium">{d.name}</span>{" "}
                <span className="font-mono text-muted-foreground">
                  ({Object.entries(d.scores).map(([k, v]) => `${k}:${v}`).join(" ")})
                </span>
                {d.explanation && <span className="text-muted-foreground"> — {d.explanation}</span>}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {major.length > 0 && (
        <Section title={`Major issues (${major.length})`}>
          <ul className="space-y-2">{major.map((i) => <IssueItem key={i.id} issue={i} />)}</ul>
        </Section>
      )}
      {minor.length > 0 && (
        <Section title={`Minor issues (${minor.length})`}>
          <ul className="space-y-2">{minor.map((i) => <IssueItem key={i.id} issue={i} />)}</ul>
        </Section>
      )}
      {report.dismissed_issues > 0 && (
        <p className="text-xs text-muted-foreground">
          {report.dismissed_issues} issue(s) raised by one reviewer were rejected by the others and are not listed.
        </p>
      )}

      <div className="grid gap-5 sm:grid-cols-2">
        {report.strengths.length > 0 && (
          <Section title="Strengths">
            <ul className="list-disc space-y-1 pl-4 text-xs">{report.strengths.map((s) => <li key={s}>{s}</li>)}</ul>
          </Section>
        )}
        {report.suggestions.length > 0 && (
          <Section title="Suggestions">
            <ol className="list-decimal space-y-1 pl-4 text-xs">{report.suggestions.map((s) => <li key={s}>{s}</li>)}</ol>
          </Section>
        )}
      </div>

      <Section title="The council">
        <ul className="space-y-0.5 text-xs text-muted-foreground">
          {report.reviewers.map((r) => (
            <li key={r.letter}>
              <span className="font-mono">Reviewer {r.letter}</span> · {r.model}
              {r.confidence !== null ? ` · confidence ${r.confidence}/5` : ""}{STATUS_NOTE[r.status]}
            </li>
          ))}
          {report.synthesized_by && <li>Synthesis · {report.synthesized_by}</li>}
        </ul>
        {report.limitations.length > 0 && (
          <ul className="list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
            {report.limitations.map((l) => <li key={l}>{l}</li>)}
          </ul>
        )}
        <p className="font-mono text-[10px] text-muted-foreground">
          {(report.usage.input_tokens + report.usage.output_tokens).toLocaleString()} tokens · rubric {report.rubric_version}
        </p>
      </Section>
    </div>
  );
}

/** A button that opens one LLM Council report (shown on the stage that produced it). */
export function CouncilReportButton({ sessionId, review, versions }: {
  sessionId: string;
  review: ReviewSummary;
  versions: DocumentVersion[];
}) {
  const [open, setOpen] = useState(false);
  const { report, error, isLoading } = useReview(sessionId, open ? review.id : null);
  const version = versions.find((v) => v.id === review.version_id);
  return (
    <>
      <Button size="xs" variant="outline" className="gap-1" onClick={() => setOpen(true)}>
        <Gavel className="size-3" />
        Council report{review.overall !== null ? ` · ${review.overall.toFixed(1)}/5` : ""}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 pr-8">
              <Gavel className="size-4" /> LLM Council report{version ? ` · V${version.number}` : ""}
              {review.overall !== null && (
                <span className="ml-auto font-mono text-base">{review.overall.toFixed(1)} / 5</span>
              )}
            </DialogTitle>
            <DialogDescription>{review.headline}</DialogDescription>
          </DialogHeader>
          {isLoading && <LoaderCircle className="size-4 animate-spin text-muted-foreground" />}
          {error && <p className="text-sm text-destructive">Could not load the report.</p>}
          {report && <ReportBody report={report} />}
        </DialogContent>
      </Dialog>
    </>
  );
}
