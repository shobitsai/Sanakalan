"use client";

import { Cpu, FileCog } from "lucide-react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useSystem } from "@/hooks/use-catalog";

/** Which model the agent uses and whether LaTeX compilation is available. */
export function SystemStatus() {
  const { data, error } = useSystem();
  if (error) return <p className="px-1 font-mono text-[11px] text-muted-foreground">Backend unreachable</p>;
  if (!data) return null;
  const { compiler, llm } = data;
  return (
    <div className="flex min-w-0 flex-col gap-1 px-1 font-mono text-[11px] text-muted-foreground">
      <span className="flex items-center gap-1.5 truncate" title={llm.chain ? `Reasoning: ${llm.chain}${llm.fast_chain ? `\nQuick edits: ${llm.fast_chain}` : ""}` : undefined}>
        <Cpu className="size-3" /> {llm.model}
      </span>
      <Tooltip>
        <TooltipTrigger render={<span className="flex items-center gap-1.5" />}>
          <FileCog className="size-3" />
          {compiler.available ? `LaTeX · ${compiler.engines.join(", ")}` : "LaTeX compiler offline"}
        </TooltipTrigger>
        <TooltipContent side="top">
          {compiler.available ? `DOCX export ${compiler.pandoc ? "available" : "unavailable"}` : compiler.error}
        </TooltipContent>
      </Tooltip>
    </div>
  );
}
