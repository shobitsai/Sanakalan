"use client";

import {
  ChevronRight,
  CircleCheck,
  CircleDashed,
  CircleHelp,
  CircleMinus,
  CircleX,
  LoaderCircle,
  Square,
  Workflow,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { VersionChip } from "@/features/chat/version-chip";
import { CouncilReportButton } from "@/features/workflow/council-report";
import { PlagiarismReportButton } from "@/features/workflow/plagiarism-report";
import { useReviews } from "@/hooks/use-sessions";
import { cn } from "@/lib/utils";
import type {
  DocumentVersion, ReviewSummary, StageRecord, StageStatus, WorkflowRun, WorkflowStatus,
} from "@/types/api";

const STAGE_ICON: Record<StageStatus, { icon: typeof CircleCheck; className: string }> = {
  pending: { icon: CircleDashed, className: "text-muted-foreground/60" },
  running: { icon: LoaderCircle, className: "animate-spin" },
  waiting: { icon: CircleHelp, className: "" },
  completed: { icon: CircleCheck, className: "text-muted-foreground" },
  skipped: { icon: CircleMinus, className: "text-muted-foreground/60" },
  failed: { icon: CircleX, className: "" },
};

const RUN_LABEL: Record<WorkflowStatus, string> = {
  running: "running",
  awaiting_input: "waiting for you",
  completed: "approved",
  stopped: "stopped",
  failed: "failed",
};

// the stages the LLM Council reviews in, and which of the run's reports each one shows
const COUNCIL_STAGES: Record<string, (reviews: ReviewSummary[]) => ReviewSummary | undefined> = {
  baseline: (reviews) => reviews.at(-1),  // the run's first report (reviews are newest first)
  final_validation: (reviews) => (reviews.length > 1 ? reviews[0] : undefined),  // a second one, if the text changed
};

// the stages that check plagiarism, and the version each one checks
const PLAGIARISM_STAGES: Record<string, (run: WorkflowRun) => string | null | undefined> = {
  baseline: (run) => run.base_version_id,  // the paper the run started from
  final_validation: (run) => run.stages.find((s) => s.name === "formatting")?.version_id,  // the candidate
};

function StageRow({ stage, run, versions, sessionId, reviews }: {
  stage: StageRecord;
  run: WorkflowRun;
  versions: DocumentVersion[];
  sessionId: string;
  reviews: ReviewSummary[];
}) {
  const started = stage.status !== "pending";
  const review = started ? COUNCIL_STAGES[stage.name]?.(reviews) : undefined;
  const checked = started ? PLAGIARISM_STAGES[stage.name]?.(run) : undefined;
  const { icon: Icon, className } = STAGE_ICON[stage.status];
  const quiet = stage.status === "pending" || stage.status === "skipped";
  return (
    <li className="flex gap-3">
      <Icon className={cn("mt-0.5 size-4 shrink-0", className)} />
      <div className="min-w-0 flex-1 space-y-1">
        <p className={cn("flex flex-wrap items-center gap-x-2 text-sm", quiet && "text-muted-foreground")}>
          {stage.title}
          {!stage.implemented && stage.phase !== null && (
            <span className="rounded border px-1 font-mono text-[10px] text-muted-foreground">placeholder · phase {stage.phase}</span>
          )}
          {stage.runs > 1 && <span className="font-mono text-[10px] text-muted-foreground">×{stage.runs}</span>}
        </p>
        {stage.summary && <p className="text-xs text-muted-foreground">{stage.summary}</p>}
        {(stage.version_id || review || checked) && (
          <div className="flex flex-wrap items-center gap-2">
            {stage.version_id && <VersionChip versionId={stage.version_id} versions={versions} />}
            {checked && <PlagiarismReportButton sessionId={sessionId} versionId={checked} versions={versions} />}
            {review && <CouncilReportButton sessionId={sessionId} review={review} versions={versions} />}
          </div>
        )}
      </div>
    </li>
  );
}

/**
 * The workflow run as a timeline of its stages (intake → … → final approval).
 * Open while the run is active; folded to one line once it has ended.
 */
export function WorkflowTimeline({ run, versions, onStop, stopping }: {
  run: WorkflowRun;
  versions: DocumentVersion[];
  onStop: () => void;
  stopping?: boolean;
}) {
  const reviews = useReviews(run.session_id).filter((r) => r.run_id === run.id);
  const active = run.status === "running" || run.status === "awaiting_input";
  const done = run.stages.filter((s) => s.status === "completed" || s.status === "skipped").length;
  return (
    <details open={active} className="group ml-8 rounded-2xl border bg-card">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-sm [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-3.5 text-muted-foreground transition-transform group-open:rotate-90" />
        <Workflow className="size-4" />
        <span className="font-medium">Workflow</span>
        <span className="font-mono text-xs text-muted-foreground">
          {RUN_LABEL[run.status]} · {done}/{run.stages.length} stages{run.options.autopilot ? " · autopilot" : ""}
        </span>
        {active && (
          <Button
            size="xs"
            variant="ghost"
            className="ml-auto gap-1 text-muted-foreground"
            disabled={stopping}
            onClick={(event) => {
              event.preventDefault();
              onStop();
            }}
          >
            <Square className="size-3" /> Stop
          </Button>
        )}
      </summary>
      <ol className="space-y-3 border-t px-4 py-3">
        {run.stages.map((stage) => (
          <StageRow key={stage.name} stage={stage} run={run} versions={versions} sessionId={run.session_id}
            reviews={reviews} />
        ))}
      </ol>
      {run.outcome && !active && <p className="border-t px-4 py-2.5 text-xs text-muted-foreground">{run.outcome}</p>}
    </details>
  );
}
