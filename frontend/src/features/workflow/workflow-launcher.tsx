"use client";

import { Play, Workflow } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Textarea } from "@/components/ui/textarea";
import { GuidelinesPanel } from "@/features/workflow/guidelines-panel";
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

/** Starts the full workflow (requirements → plan → checks → formatting → validation → approval). */
export function WorkflowLauncher({ sessionId, onStart, disabled }: {
  sessionId: string;
  onStart: (options: Partial<WorkflowOptions>) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [autopilot, setAutopilot] = useState(false);
  const [humanisation, setHumanisation] = useState(false);
  const [instructions, setInstructions] = useState("");

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger render={<Button variant="ghost" size="sm" disabled={disabled} className="shrink-0 gap-1.5 text-muted-foreground" />}>
        <Workflow />
        <span className="hidden text-foreground sm:inline">Workflow</span>
      </PopoverTrigger>
      <PopoverContent align="start" side="top" className="max-h-[85vh] w-96 overflow-y-auto">
        <div className="px-1.5 pt-1">
          <p className="text-sm font-medium">Run the full workflow</p>
          <p className="text-xs text-muted-foreground">
            Requirements, plan, plagiarism check and council review, targeted revision (you review every edit),
            formatting, final validation — then you approve the final version.
          </p>
        </div>
        <Toggle checked={autopilot} onChange={setAutopilot} label="Autopilot"
                hint="Accept routine decisions for me. Rule conflicts, plagiarism findings, every change to your wording and the final approval always ask." />
        <Toggle checked={humanisation} onChange={setHumanisation} label="Humanisation pass"
                hint="Clearer wording for your prose paragraphs — citations, numbers and LaTeX are locked and checked, and you accept or reject each section. Not for evading AI detectors; many journals ask you to disclose AI-assisted editing." />
        <div className="space-y-1.5 px-1.5">
          <label htmlFor="workflow-requirements" className="block text-sm">Your requirements</label>
          <Textarea
            id="workflow-requirements"
            value={instructions}
            onChange={(event) => setInstructions(event.target.value)}
            placeholder="Optional, e.g. “at most 12 pages, abstract under 200 words”"
            rows={2}
            maxLength={4000}
            className="max-h-32 text-xs md:text-xs"
          />
        </div>
        <GuidelinesPanel sessionId={sessionId} />
        <Button
          size="sm"
          className="gap-1.5"
          onClick={() => {
            setOpen(false);
            onStart({ autopilot, humanisation, instructions: instructions.trim() });
          }}
        >
          <Play className="size-3.5" /> Start workflow
        </Button>
      </PopoverContent>
    </Popover>
  );
}
