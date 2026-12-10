"use client";

import { BadgeCheck, Check, ChevronDown, CircleAlert, CircleCheck, FileUp, PenLine, PencilLine, Sparkles, Wand } from "lucide-react";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { timeAgo, VERSION_KIND_LABEL } from "@/lib/format";
import type { DocumentVersion } from "@/types/api";

const KIND_ICON = {
  original: FileUp, formatted: Sparkles, edited: PencilLine, revised: PenLine, humanised: Wand, final: BadgeCheck,
} as const;

function Validation({ version }: { version: DocumentVersion }) {
  if (version.validation_passed === null) return null;
  return version.validation_passed
    ? <CircleCheck className="size-3.5 text-muted-foreground" aria-label="All required checks pass" />
    : <CircleAlert className="size-3.5" aria-label={`${version.error_count} issue(s)`} />;
}

export function VersionSelect({ versions, selected, onSelect }: {
  versions: DocumentVersion[];
  selected: DocumentVersion;
  onSelect: (id: string) => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button variant="ghost" size="sm" className="gap-1.5" />}>
        <span className="font-mono">V{selected.number}</span>
        <span className="hidden text-muted-foreground @sm:inline">{VERSION_KIND_LABEL[selected.kind]}</span>
        <ChevronDown className="hidden opacity-60 @xs:block" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-72">
        {[...versions].reverse().map((version) => {
          const Icon = KIND_ICON[version.kind];
          return (
            <DropdownMenuItem key={version.id} onClick={() => onSelect(version.id)} className="gap-2">
              <Check className={version.id === selected.id ? "opacity-100" : "opacity-0"} />
              <Icon className="text-muted-foreground" />
              <span className="font-mono">V{version.number}</span>
              <span>{VERSION_KIND_LABEL[version.kind]}</span>
              <span className="ml-auto flex items-center gap-2 font-mono text-[11px] text-muted-foreground">
                <Validation version={version} />
                {timeAgo(version.created_at)}
              </span>
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
