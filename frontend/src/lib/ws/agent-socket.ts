/**
 * agent-socket.ts — Live Formatting Agent runs over a WebSocket (no React).
 *
 *   client → {"command": "run", instructions?, journal_id?, article_type?}
 *            {"command": "answer", answers}
 *            {"command": "workflow", autopilot?, humanisation?, max_revision_rounds?}
 *            {"command": "decide", answers}       (decision id → answer)
 *            {"command": "stop_workflow"}
 *   server → WorkspaceEvent {type, message, data}
 *
 * Commands sent before the socket is open are queued; a dropped connection
 * reconnects automatically until close() is called.
 */

import { appConfig } from "@/config/app.config";
import type { Answers, WorkflowOptions, WorkspaceEvent } from "@/types/api";

export interface AgentSocketHandlers {
  onEvent: (event: WorkspaceEvent) => void;
  onConnectionChange?: (connected: boolean) => void;
}

export class AgentSocket {
  private socket: WebSocket | null = null;
  private queue: string[] = [];
  private closed = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly sessionId: string,
    private readonly handlers: AgentSocketHandlers,
  ) {}

  connect(): void {
    this.closed = false;
    const { wsBaseUrl, agentSocketPath } = appConfig.api;
    const socket = new WebSocket(`${wsBaseUrl}${agentSocketPath}/${this.sessionId}`);
    this.socket = socket;

    socket.onopen = () => {
      this.handlers.onConnectionChange?.(true);
      this.queue.splice(0).forEach((message) => socket.send(message));
    };
    socket.onmessage = (message) => this.handlers.onEvent(JSON.parse(message.data) as WorkspaceEvent);
    socket.onclose = () => {
      this.handlers.onConnectionChange?.(false);
      if (!this.closed) {
        this.reconnectTimer = setTimeout(() => this.connect(), appConfig.timing.socketReconnectMs);
      }
    };
  }

  run(options: { instructions?: string; journalId?: string; articleType?: string } = {}): void {
    this.send({
      command: "run",
      instructions: options.instructions ?? "",
      journal_id: options.journalId,
      article_type: options.articleType,
    });
  }

  answer(answers: Answers): void {
    this.send({ command: "answer", answers });
  }

  workflow(options: Partial<WorkflowOptions> = {}): void {
    this.send({ command: "workflow", ...options });
  }

  decide(answers: Answers): void {
    this.send({ command: "decide", answers });
  }

  stopWorkflow(): void {
    this.send({ command: "stop_workflow" });
  }

  close(): void {
    this.closed = true;
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.socket?.close();
    this.socket = null;
  }

  private send(payload: Record<string, unknown>): void {
    const message = JSON.stringify(payload);
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(message);
    else this.queue.push(message);
  }
}
