"use client";

import { Play, Workflow } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { WorkflowOptions } from "@/types/api";

function Toggle({ checked, onChange, label, hint }: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  hint: string;
}) {
  return (
    <label className="flex cursor-pointer gap-2.5 rounded-md p-1.5 hover:bg-accent">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} className="mt-0.5 accent-foreground" />
      <span className="space-y-0.5">
        <span className="block text-sm">{label}</span>
        <span className="block text-xs text-muted-foreground">{hint}</span>
      </span>
    </label>
  );
}

/** Starts the full workflow (plan → checks → formatting → validation → approval) with its options. */
export function WorkflowLauncher({ onStart, disabled }: {
  onStart: (options: Partial<WorkflowOptions>) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [autopilot, setAutopilot] = useState(false);
  const [humanisation, setHumanisation] = useState(false);

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger render={<Button variant="ghost" size="sm" disabled={disabled} className="shrink-0 gap-1.5 text-muted-foreground" />}>
        <Workflow />
        <span className="hidden text-foreground sm:inline">Workflow</span>
      </PopoverTrigger>
      <PopoverContent align="start" side="top" className="w-80">
        <div className="px-1.5 pt-1">
          <p className="text-sm font-medium">Run the full workflow</p>
          <p className="text-xs text-muted-foreground">
            Plan, plagiarism check, formatting, final validation — then you approve the final version.
          </p>
        </div>
        <Toggle checked={autopilot} onChange={setAutopilot} label="Autopilot"
                hint="Accept recommended plan decisions for me. Plagiarism findings and the final approval always ask." />
        <Toggle checked={humanisation} onChange={setHumanisation} label="Humanisation pass"
                hint="Opt-in readability pass (arrives in Phase 6 — skipped for now)." />
        <Button
          size="sm"
          className="gap-1.5"
          onClick={() => {
            setOpen(false);
            onStart({ autopilot, humanisation });
          }}
        >
          <Play className="size-3.5" /> Start workflow
        </Button>
      </PopoverContent>
    </Popover>
  );
}
