/**
 * use-agent-run.ts — Live runs for one session: chat (Formatting Agent) and full workflow.
 * Owns the AgentSocket; exposes the run's events and run/answer/workflow/decide actions,
 * and refreshes the session's data whenever the agent reaches a milestone.
 * Runs live on the server: on (re)connecting, the server replays the run in
 * progress, so a reload or a dropped connection picks up where it was.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { mutate } from "swr";

import { keys } from "@/hooks/keys";
import { refreshSession } from "@/hooks/use-sessions";
import { AgentSocket } from "@/lib/ws/agent-socket";
import type { Answers, DocumentVersion, WorkflowOptions, WorkflowRun, WorkspaceEvent } from "@/types/api";

const MILESTONES = new Set(["questions", "decisions", "version", "done", "error"]);
const RUN_ENDS = new Set(["questions", "decisions", "done", "error"]);

interface Options {
  onVersion?: (version: DocumentVersion) => void;
}

export function useAgentRun(sessionId: string, { onVersion }: Options = {}) {
  const [events, setEvents] = useState<WorkspaceEvent[]>([]);
  const [running, setRunning] = useState(false);
  const [connected, setConnected] = useState(false);
  const socketRef = useRef<AgentSocket | null>(null);
  const onVersionRef = useRef(onVersion);

  useEffect(() => {
    onVersionRef.current = onVersion;
  }, [onVersion]);

  useEffect(() => {
    const socket = new AgentSocket(sessionId, {
      onConnectionChange: (isConnected) => {
        setConnected(isConnected);
        if (!isConnected) return;
        setEvents([]); // the server replays the run in progress
        void refreshSession(sessionId); // catch up on what happened while disconnected
      },
      onEvent: (event) => {
        setEvents((previous) => [...previous, event]);
        setRunning(!RUN_ENDS.has(event.type));
        if (event.type === "version") onVersionRef.current?.(event.data.version as DocumentVersion);
        // workflow events carry the run: the timeline updates without a request
        if (event.data.run) void mutate(keys.workflow(sessionId), event.data.run as WorkflowRun, { revalidate: false });
        if (MILESTONES.has(event.type)) void refreshSession(sessionId);
      },
    });
    socket.connect();
    socketRef.current = socket;
    return () => socket.close();
  }, [sessionId]);

  const start = useCallback(
    (options: { instructions?: string; journalId?: string; articleType?: string } = {}) => {
      setEvents([]);
      setRunning(true);
      socketRef.current?.run(options);
      void refreshSession(sessionId); // shows the user's message + "running" status at once
    },
    [sessionId],
  );

  const answer = useCallback(
    (answers: Answers) => {
      setEvents([]);
      setRunning(true);
      socketRef.current?.answer(answers);
    },
    [],
  );

  const startWorkflow = useCallback(
    (options: Partial<WorkflowOptions> = {}) => {
      setEvents([]);
      setRunning(true);
      socketRef.current?.workflow(options);
    },
    [],
  );

  const decide = useCallback((answers: Answers) => {
    setEvents([]);
    setRunning(true);
    socketRef.current?.decide(answers);
  }, []);

  const stopWorkflow = useCallback(() => socketRef.current?.stopWorkflow(), []);

  return { events, running, connected, start, answer, startWorkflow, decide, stopWorkflow };
}
