/** use-sessions.ts — The session list (sidebar) and one session's data. */

import { useCallback } from "react";
import useSWR, { mutate } from "swr";

import { appConfig } from "@/config/app.config";
import { requirementsApi, reviewsApi, sessionsApi, versionsApi, workflowApi } from "@/lib/api";
import { keys } from "@/hooks/keys";

export function useSessions() {
  const { data: sessions = [], error, isLoading } = useSWR(keys.sessions, sessionsApi.list, {
    refreshInterval: appConfig.timing.sessionsRefreshMs,
  });

  const rename = useCallback(async (id: string, title: string) => {
    await sessionsApi.update(id, { title });
    await Promise.all([mutate(keys.sessions), mutate(keys.session(id))]);
  }, []);

  const remove = useCallback(async (id: string) => {
    await sessionsApi.remove(id);
    await mutate(keys.sessions);
  }, []);

  return { sessions, error, isLoading, rename, remove };
}

/** Everything the chat + document pane need about one session. */
export function useSession(sessionId: string) {
  const session = useSWR(keys.session(sessionId), () => sessionsApi.get(sessionId));
  const messages = useSWR(keys.messages(sessionId), () => sessionsApi.messages(sessionId));
  const versions = useSWR(keys.versions(sessionId), () => versionsApi.list(sessionId));
  const questions = useSWR(keys.questions(sessionId), () => sessionsApi.questions(sessionId));

  return {
    session: session.data,
    messages: messages.data ?? [],
    versions: versions.data ?? [],
    questions: questions.data ?? [],
    isLoading: session.isLoading,
    error: session.error,
  };
}

/** The session's latest workflow run and the decisions it waits for. */
export function useWorkflow(sessionId: string) {
  const run = useSWR(keys.workflow(sessionId), () => workflowApi.latest(sessionId));
  const decisions = useSWR(keys.decisions(sessionId), () => workflowApi.decisions(sessionId, true));
  return { run: run.data ?? null, pending: decisions.data ?? [] };
}

/** Every workflow decision of the session — asked, answered or skipped — for the chat history. */
export function useDecisionLog(sessionId: string) {
  const { data } = useSWR(keys.decisionLog(sessionId), () => workflowApi.decisions(sessionId));
  return data ?? [];
}

/** The paper's journal guidelines (read when added) and the requirement sets runs approved. */
export function useRequirements(sessionId: string) {
  const guidelines = useSWR(keys.guidelines(sessionId), () => requirementsApi.guidelines(sessionId));
  const sets = useSWR(keys.requirements(sessionId), () => requirementsApi.sets(sessionId));
  return { guidelines: guidelines.data ?? [], sets: sets.data ?? [], refresh: () => guidelines.mutate() };
}

/** The paper's LLM Council reports (summaries, newest first). */
export function useReviews(sessionId: string) {
  const { data } = useSWR(keys.reviews(sessionId), () => reviewsApi.list(sessionId));
  return data ?? [];
}

/** One full council report, loaded when `reviewId` is set. */
export function useReview(sessionId: string, reviewId: string | null) {
  const { data, error, isLoading } = useSWR(reviewId ? keys.review(sessionId, reviewId) : null,
    () => reviewsApi.get(sessionId, reviewId as string));
  return { report: data, error, isLoading };
}

/** The latest plagiarism check recorded for one version (from its validation ledger), if any. */
export function usePlagiarismCheck(sessionId: string, versionId: string | null) {
  const { data } = useSWR(versionId ? keys.ledger(sessionId, versionId) : null,
    () => workflowApi.ledger(sessionId, versionId as string));
  return data?.filter((r) => r.check_family === "similarity").at(-1);
}

/** Re-fetch every view of a session (after a run step, an upload, a recompile …). */
export async function refreshSession(sessionId: string): Promise<void> {
  await Promise.all([
    mutate(keys.session(sessionId)),
    mutate(keys.messages(sessionId)),
    mutate(keys.versions(sessionId)),
    mutate(keys.questions(sessionId)),
    mutate(keys.workflow(sessionId)),
    mutate(keys.decisions(sessionId)),
    mutate(keys.decisionLog(sessionId)),
    mutate(keys.requirements(sessionId)),
    mutate(keys.reviews(sessionId)),
    mutate((key) => Array.isArray(key) && key[0] === "ledger" && key[1] === sessionId),
    mutate(keys.sessions),
  ]);
}
