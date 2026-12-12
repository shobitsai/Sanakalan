"use client";

import { FileText, Link2, Loader2, Paperclip, Plus, Quote, Trash2 } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useRequirements } from "@/hooks/use-sessions";
import { requirementsApi } from "@/lib/api";
import type { Guideline, SourcedRule } from "@/types/api";

/** How each rule setting reads (mirrors app/requirements/settings.py). */
const SETTING_LABELS: Record<string, [label: string, unit?: string]> = {
  columns: ["Columns"],
  font_size_pt: ["Body font size", "pt"],
  line_spacing: ["Line spacing"],
  paper: ["Paper size"],
  double_blind: ["Anonymous (double-blind)"],
  line_numbers: ["Line numbers"],
  max_pages: ["Page limit", "pages"],
  max_words: ["Word limit", "words"],
  max_figures: ["Figure limit", "figures"],
  max_tables: ["Table limit", "tables"],
  max_references: ["Reference limit", "references"],
  title_max_words: ["Title length", "words"],
  abstract_max_words: ["Abstract limit", "words"],
  abstract_min_words: ["Minimum abstract length", "words"],
  keywords_required: ["Keywords required"],
  keywords_min: ["Minimum keywords"],
  keywords_max: ["Maximum keywords"],
  citation_style: ["Citation style"],
};

export function describeRule(rule: SourcedRule): string {
  const [label, unit] = SETTING_LABELS[rule.setting] ?? [rule.setting];
  const value = rule.value === null ? (unit ? "no limit" : "not set")
    : typeof rule.value === "boolean" ? (rule.value ? "yes" : "no")
    : `${rule.value}${unit ? ` ${unit}` : ""}`;
  return `${label}: ${value}`;
}

const KIND_ICON = { text: FileText, url: Link2, pdf: Paperclip } as const;

function GuidelineItem({ guideline, onRemove }: { guideline: Guideline; onRemove: () => void }) {
  const Icon = KIND_ICON[guideline.kind];
  return (
    <details className="group rounded-md border px-2 py-1.5 text-xs">
      <summary className="flex cursor-pointer list-none items-center gap-1.5">
        <Icon className="size-3.5 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1 truncate" title={guideline.label}>{guideline.label}</span>
        <span className="shrink-0 text-muted-foreground">
          {guideline.rules.length} rule{guideline.rules.length === 1 ? "" : "s"}
        </span>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={`Remove ${guideline.label}`}
          onClick={(event) => {
            event.preventDefault();
            onRemove();
          }}
        >
          <Trash2 />
        </Button>
      </summary>
      <ul className="mt-1.5 space-y-1.5 border-t pt-1.5">
        {guideline.rules.map((rule) => (
          <li key={`${rule.setting}:${String(rule.value)}`}>
            <span className="font-medium">{describeRule(rule)}</span>
            <span className="mt-0.5 flex gap-1 text-muted-foreground">
              <Quote className="mt-0.5 size-3 shrink-0" />
              <span className="italic">{rule.quote}</span>
            </span>
          </li>
        ))}
        {guideline.notes.map((note) => (
          <li key={note} className="text-muted-foreground">{note}</li>
        ))}
      </ul>
    </details>
  );
}

/** The paper's journal guidelines: paste text, a link or a PDF; each is read once and its rules listed. */
export function GuidelinesPanel({ sessionId }: { sessionId: string }) {
  const { guidelines, refresh } = useRequirements(sessionId);
  const [draft, setDraft] = useState("");
  const [reading, setReading] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const add = async (work: () => Promise<Guideline>) => {
    setReading(true);
    try {
      const added = await work();
      toast.success(`${added.label}: ${added.rules.length} rule(s) found`);
      setDraft("");
      await refresh();
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setReading(false);
    }
  };

  const submit = () => {
    const text = draft.trim();
    if (!text || reading) return;
    void add(() => /^https?:\/\/\S+$/.test(text)
      ? requirementsApi.addUrl(sessionId, text)
      : requirementsApi.addText(sessionId, text));
  };

  const remove = async (guideline: Guideline) => {
    try {
      await requirementsApi.remove(sessionId, guideline.id);
      await refresh();
    } catch (error) {
      toast.error((error as Error).message);
    }
  };

  return (
    <div className="space-y-1.5 px-1.5">
      <p className="text-sm">Journal guidelines</p>
      <p className="text-xs text-muted-foreground">
        Rules found here are checked against the journal profile and your paper; you resolve any conflict.
      </p>
      {guidelines.map((guideline) => (
        <GuidelineItem key={guideline.id} guideline={guideline} onRemove={() => void remove(guideline)} />
      ))}
      <Textarea
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        placeholder="Paste the guidelines, or a link to them"
        rows={2}
        readOnly={reading}  // not disabled: a disabled control drops focus and that closes the popover
        className="max-h-32 text-xs md:text-xs"
      />
      <div className="flex items-center gap-1.5">
        <Button size="xs" variant="outline" className="gap-1 aria-disabled:opacity-50" aria-disabled={reading || !draft.trim()}
                onClick={submit}>
          <Plus /> Add
        </Button>
        <Button size="xs" variant="outline" className="gap-1 aria-disabled:opacity-50" aria-disabled={reading}
                onClick={() => !reading && fileInput.current?.click()}>
          <Paperclip /> PDF or text file
        </Button>
        {reading && (
          <span className="flex items-center gap-1 text-xs text-muted-foreground">
            <Loader2 className="size-3 animate-spin" /> Reading…
          </span>
        )}
        <input
          ref={fileInput}
          type="file"
          accept=".pdf,.txt,.md"
          hidden
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) void add(() => requirementsApi.addFile(sessionId, file));
          }}
        />
      </div>
    </div>
  );
}
