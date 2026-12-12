"use client";

import { CircleHelp, CornerDownRight } from "lucide-react";

import { cn } from "@/lib/utils";
import type { Answers, ChatMessage, Decision, Question } from "@/types/api";

/** One question and what was answered (null answer → still waiting, "" → skipped). */
export interface QA {
  id: string;
  prompt: string;
  answer: string | null;
  skipped?: boolean;
  by?: "user" | "autopilot" | null;
}

const LONG = 280;

function shorten(text: string): string {
  return text.length > LONG ? `${text.slice(0, LONG).trimEnd()}…` : text;
}

function optionLabel(options: { id: string; label: string }[], answer: string): string {
  return options.find((option) => option.id === answer)?.label ?? answer;
}

/** A workflow decision as asked and (if so) answered. */
export function decisionQA(decision: Decision): QA {
  const answered = decision.status === "answered" && decision.answer;
  return {
    id: decision.id,
    prompt: decision.prompt,
    answer: answered ? optionLabel(decision.options, decision.answer as string) : decision.status === "pending" ? null : "",
    skipped: decision.status !== "pending" && !answered,
    by: decision.answered_by,
  };
}

/** The formatting agent's questions answered in one message (question id → answer). */
export function answerQAs(answers: Answers, questions: Map<string, Question>): QA[] {
  return Object.entries(answers).map(([id, value]) => {
    const question = questions.get(id);
    return {
      id,
      prompt: question?.prompt ?? id,
      answer: value ? (question ? optionLabel(question.options, value) : value) : "",
      skipped: !value,
      by: "user",
    };
  });
}

/** The decisions a chat message refers to: by id, or (older messages) the ones the user answered with it. */
export function messageDecisions(message: ChatMessage, decisions: Decision[]): Decision[] {
  const ids = message.data.decision_ids as string[] | undefined;
  if (ids?.length) {
    const byId = new Map(decisions.map((decision) => [decision.id, decision]));
    return ids.map((id) => byId.get(id)).filter((decision): decision is Decision => Boolean(decision));
  }
  const runId = message.data.workflow_run_id as string | undefined;
  if (message.role !== "user" || !runId || !message.content.startsWith("Answered")) return [];
  const sent = Date.parse(message.created_at);
  return decisions.filter((decision) => decision.run_id === runId && decision.answered_by !== "autopilot"
    && decision.answered_at && Math.abs(Date.parse(decision.answered_at) - sent) < 15_000);
}

/** "Question → answer" lines under a chat message. */
export function QAList({ items, className }: { items: QA[]; className?: string }) {
  if (!items.length) return null;
  return (
    <ul className={cn("space-y-2 text-xs", className)}>
      {items.map((item) => (
        <li key={item.id} className="space-y-0.5">
          <p className="flex gap-1.5 text-muted-foreground">
            <CircleHelp className="mt-0.5 size-3 shrink-0" /> <span className="whitespace-pre-wrap">{shorten(item.prompt)}</span>
          </p>
          <p className="flex gap-1.5 pl-0.5">
            <CornerDownRight className="mt-0.5 size-3 shrink-0 text-muted-foreground" />
            {item.answer === null ? (
              <span className="italic text-muted-foreground">waiting for your answer</span>
            ) : item.skipped ? (
              <span className="italic text-muted-foreground">skipped</span>
            ) : (
              <span className="font-medium whitespace-pre-wrap">
                {shorten(item.answer)}
                {item.by === "autopilot" && <span className="font-normal text-muted-foreground"> · autopilot</span>}
              </span>
            )}
          </p>
        </li>
      ))}
    </ul>
  );
}
