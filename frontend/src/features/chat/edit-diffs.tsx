"use client";

import { ChevronRight, TriangleAlert } from "lucide-react";
import { useMemo } from "react";

import { wordDiff } from "@/lib/diff";
import { cn } from "@/lib/utils";
import type { ContentEdit } from "@/types/api";

/** What the agent changed in the text — one collapsible before/after diff per change (edit, addition, removal). */
export function EditDiffs({ edits }: { edits: ContentEdit[] }) {
  return (
    <div className="space-y-2">
      {edits.map((edit, i) => <EditDiff key={i} edit={edit} defaultOpen={edits.length === 1} />)}
    </div>
  );
}

export function EditDiff({ edit, defaultOpen, note }: { edit: ContentEdit; defaultOpen: boolean; note?: string }) {
  const segments = useMemo(() => wordDiff(edit.before, edit.after), [edit.before, edit.after]);
  const words = (text: string) => text.split(/\s+/).filter(Boolean).length;

  return (
    <details open={defaultOpen} className="group rounded-xl border">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-xs [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-3.5 shrink-0 transition-transform group-open:rotate-90" />
        <span className="min-w-0 flex-1 truncate font-medium">{edit.title ?? `Edited ${edit.part}`}</span>
        <span className="shrink-0 font-mono text-[11px] text-muted-foreground">
          {!edit.before ? `+${words(edit.after)}` : !edit.after ? `−${words(edit.before)}` : `${words(edit.before)} → ${words(edit.after)}`} words
        </span>
      </summary>
      <div className="space-y-2 border-t px-3 py-2.5">
        {(edit.warnings ?? []).map((warning) => (
          <p key={warning} className="flex items-start gap-1.5 text-xs">
            <TriangleAlert className="mt-0.5 size-3.5 shrink-0" /> {warning}
          </p>
        ))}
        {!edit.before || !edit.after ? (
          // wholly new or wholly removed text reads better plain than as one long diff run
          <div className={cn("border-l-2 pl-3", !edit.after && "border-dashed")}>
            <p className="mb-1 font-mono text-[10px] text-muted-foreground uppercase">{edit.after ? "New text" : "Removed"}</p>
            <p className={cn("text-sm leading-relaxed whitespace-pre-wrap", !edit.after && "text-muted-foreground line-through")}>
              {edit.after || edit.before}
            </p>
          </div>
        ) : segments ? (
          <p className="text-sm leading-relaxed whitespace-pre-wrap">
            {segments.map((segment, i) => (
              <span
                key={i}
                className={cn(
                  // a gap so a replaced word and its replacement don't run together
                  segment.kind === "removed" && "mr-1 text-muted-foreground line-through decoration-1",
                  segment.kind === "added" && "font-medium underline decoration-2 underline-offset-2",
                )}
              >
                {segment.text}
              </span>
            ))}
          </p>
        ) : (
          <div className="grid gap-2 text-sm sm:grid-cols-2">
            <p className="text-muted-foreground whitespace-pre-wrap">{edit.before}</p>
            <p className="whitespace-pre-wrap">{edit.after}</p>
          </div>
        )}
        <p className="font-mono text-[10px] text-muted-foreground">
          {edit.before && edit.after && (
            <><span className="line-through">removed</span> · <span className="underline decoration-2 underline-offset-2">added</span> · </>
          )}
          {note ?? "nothing else in the paper changed — earlier versions stay in the version menu"}
        </p>
      </div>
    </details>
  );
}
