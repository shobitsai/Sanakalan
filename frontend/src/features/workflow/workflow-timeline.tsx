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
import { cn } from "@/lib/utils";
import type { DocumentVersion, StageRecord, StageStatus, WorkflowRun, WorkflowStatus } from "@/types/api";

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

function StageRow({ stage, versions }: { stage: StageRecord; versions: DocumentVersion[] }) {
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
        {stage.version_id && <VersionChip versionId={stage.version_id} versions={versions} />}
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
        {run.stages.map((stage) => <StageRow key={stage.name} stage={stage} versions={versions} />)}
      </ol>
      {run.outcome && !active && <p className="border-t px-4 py-2.5 text-xs text-muted-foreground">{run.outcome}</p>}
    </details>
  );
}
