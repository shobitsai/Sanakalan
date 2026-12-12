"use client";

import { FileQuestion, PanelRightOpen } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import { toast } from "sonner";

import { EmptyState } from "@/components/common/empty-state";
import { IconButton } from "@/components/common/icon-button";
import { StatusIcon, statusLabel } from "@/components/common/status-icon";
import { Skeleton } from "@/components/ui/skeleton";
import { refreshSession, useDecisionLog, useSession, useWorkflow } from "@/hooks/use-sessions";
import { useAgentRun } from "@/hooks/use-agent-run";
import { ApiError, sessionsApi } from "@/lib/api";
import { JournalPicker } from "@/features/journals";
import { useWorkspace } from "@/features/workspace";
import { DecisionCard, WorkflowLauncher, WorkflowTimeline } from "@/features/workflow";
import { AgentActivity } from "@/features/chat/agent-activity";
import { Composer } from "@/features/chat/composer";
import { MessageItem } from "@/features/chat/message-item";
import { QuestionCard } from "@/features/chat/question-card";
import type { Submission } from "@/features/chat/types";
import { uploadAttachment } from "@/features/chat/upload";
import type { JournalChoice, Question } from "@/types/api";

export function ChatView({ sessionId }: { sessionId: string }) {
  const { session, messages, versions, questions, isLoading, error } = useSession(sessionId);
  const { pendingRun, setPendingRun, paneOpen, setPaneOpen, selectVersion, setPaneTab } = useWorkspace();
  const { run: workflow, pending: decisions } = useWorkflow(sessionId);
  const decisionLog = useDecisionLog(sessionId);
  // every question the formatting agent asked in this chat, so answers can be shown next to them
  const askedQuestions = useMemo(() => new Map<string, Question>(
    messages.flatMap((message) => (message.data.questions ?? []).map((question) => [question.id, question] as const)),
  ), [messages]);
  const { events, running, start, answer, startWorkflow, decide, stopWorkflow } = useAgentRun(sessionId, {
    onVersion: (version) => {
      selectVersion(version.id);
      setPaneTab(version.artifacts.pdf ? "pdf" : "latex");
    },
  });
  const bottom = useRef<HTMLDivElement>(null);

  // a run requested on the start screen begins as soon as its session opens
  useEffect(() => {
    if (pendingRun?.sessionId !== sessionId) return;
    setPendingRun(null);
    start({ instructions: pendingRun.instructions });
  }, [pendingRun, sessionId, setPendingRun, start]);

  useEffect(() => {
    // block body: scrollIntoView returns a Promise in newer browsers, and effects may only return a cleanup
    void bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, events.length, questions.length, decisions.length]);

  if (error) {
    return (
      <EmptyState
        icon={<FileQuestion />}
        title={error instanceof ApiError && error.status === 404 ? "This paper no longer exists" : "Could not load this paper"}
        description={error instanceof ApiError && error.status === 404 ? "It may have been deleted." : (error as Error).message}
      />
    );
  }
  if (isLoading || !session) {
    return <div className="space-y-4 p-8">{[1, 2, 3].map((i) => <Skeleton key={i} className="h-16" />)}</div>;
  }

  const awaiting = session.status === "awaiting_input" && questions.length > 0 && !running;
  const workflowActive = workflow?.status === "running" || workflow?.status === "awaiting_input";
  const deciding = workflow?.status === "awaiting_input" && decisions.length > 0 && !running;
  const busy = running || workflowActive;
  const hasPaper = versions.length > 0;
  const journal: JournalChoice = { journalId: session.journal_id, articleType: session.article_type };

  async function changeJournal(choice: JournalChoice) {
    try {
      await sessionsApi.update(sessionId, { journal_id: choice.journalId, article_type: choice.articleType });
      await refreshSession(sessionId);
    } catch (error) {
      toast.error((error as Error).message);
    }
  }

  async function submit({ instructions, attachment }: Submission) {
    try {
      if (attachment) await uploadAttachment(sessionId, attachment);
      start({ instructions });
    } catch (error) {
      toast.error((error as Error).message);
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b px-4">
        <div className="flex min-w-0 items-center gap-2">
          <StatusIcon status={running ? "running" : deciding ? "awaiting_input" : session.status} />
          <h1 className="truncate font-serif text-base">{session.title}</h1>
          <span className="hidden font-mono text-[11px] text-muted-foreground md:inline">
            {deciding ? "Waiting for your decisions" : statusLabel(running ? "running" : session.status)}
          </span>
        </div>
        {!paneOpen && <IconButton label="Open document" onClick={() => setPaneOpen(true)}><PanelRightOpen /></IconButton>}
      </header>

      <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-6">
          {messages.map((message) => <MessageItem key={message.id} message={message} versions={versions}
            decisions={decisionLog} questions={askedQuestions} />)}
          {workflow && (
            <WorkflowTimeline run={workflow} versions={versions} onStop={stopWorkflow} />
          )}
          <AgentActivity events={events} running={running} />
          {deciding && (
            <DecisionCard key={decisions.map((d) => d.id).join()} decisions={decisions} stages={workflow.stages} onDecide={decide} />
          )}
          {awaiting && <QuestionCard key={questions.map((q) => q.id).join()} questions={questions} onAnswer={answer} />}
          <div ref={bottom} />
        </div>
      </div>

      <div className="mx-auto w-full max-w-3xl shrink-0 px-4 pb-4">
        <Composer
          onSubmit={submit}
          requirePaper={!hasPaper}
          disabled={awaiting || workflowActive}
          busy={running}
          placeholder={
            deciding ? "Make the decisions above to continue the workflow"
              : workflowActive ? "The workflow is running — stop it to chat with the agent"
              : awaiting ? "Answer the agent's questions above to continue"
              : hasPaper ? "Ask for changes, e.g. “shorten the abstract to 150 words” or “use single column”"
              : "Attach your paper to begin"
          }
          toolbar={
            <>
              <JournalPicker value={journal} onChange={changeJournal} disabled={busy} />
              {hasPaper && <WorkflowLauncher sessionId={sessionId} onStart={startWorkflow} disabled={busy || awaiting} />}
            </>
          }
        />
        <p className="mt-2 text-center font-mono text-[10px] text-muted-foreground">
          The agent formats and asks — it never rewrites your content without asking.
        </p>
      </div>
    </div>
  );
}
