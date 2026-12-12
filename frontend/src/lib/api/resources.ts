/**
 * resources.ts — One small object per backend resource.
 * Components never call fetch directly: they use hooks, which use these.
 */

import { apiUrl, http } from "@/lib/api/client";
import type {
  Answers,
  ChatMessage,
  Decision,
  Guideline,
  LedgerEntry,
  DocumentVersion,
  JournalSummary,
  Question,
  RecompileResponse,
  RequirementSet,
  Session,
  SystemInfo,
  ValidationReport,
  VersionFileName,
  WorkflowOptions,
  WorkflowRun,
  WorkspaceEvent,
  ReviewReport,
  ReviewSummary,
} from "@/types/api";

export const systemApi = {
  info: () => http.get<SystemInfo>("/system"),
};

export const journalsApi = {
  list: () => http.get<JournalSummary[]>("/journals"),
};

export const sessionsApi = {
  list: () => http.get<Session[]>("/sessions"),
  get: (id: string) => http.get<Session>(`/sessions/${id}`),
  create: (body: { title?: string; journal_id?: string; article_type?: string }) =>
    http.post<Session>("/sessions", body),
  update: (id: string, body: { title?: string; journal_id?: string; article_type?: string }) =>
    http.patch<Session>(`/sessions/${id}`, body),
  remove: (id: string) => http.delete(`/sessions/${id}`),
  messages: (id: string) => http.get<ChatMessage[]>(`/sessions/${id}/messages`),
  questions: (id: string) => http.get<Question[]>(`/sessions/${id}/questions`),
};

export const papersApi = {
  uploadFile: (sessionId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return http.postForm<{ version: DocumentVersion }>(`/sessions/${sessionId}/document`, form);
  },
  uploadText: (sessionId: string, text: string) => {
    const form = new FormData();
    form.append("text", text);
    return http.postForm<{ version: DocumentVersion }>(`/sessions/${sessionId}/document`, form);
  },
};

/** REST fallbacks; the live UI drives runs over the WebSocket (lib/ws). */
export const runsApi = {
  start: (sessionId: string, body: { instructions?: string; journal_id?: string; article_type?: string }) =>
    http.post<WorkspaceEvent[]>(`/sessions/${sessionId}/runs`, body),
  answer: (sessionId: string, answers: Answers) =>
    http.post<WorkspaceEvent[]>(`/sessions/${sessionId}/answers`, { answers }),
};

/** The full workflow; the live UI starts it and answers decisions over the WebSocket. */
export const workflowApi = {
  latest: (sessionId: string) => http.get<WorkflowRun | null>(`/sessions/${sessionId}/workflow`),
  start: (sessionId: string, options: Partial<WorkflowOptions> = {}) =>
    http.post<WorkflowRun>(`/sessions/${sessionId}/workflow`, options),
  stop: (sessionId: string) => http.post<WorkflowRun>(`/sessions/${sessionId}/workflow/stop`, {}),
  decisions: (sessionId: string, pending = false) =>
    http.get<Decision[]>(`/sessions/${sessionId}/decisions${pending ? "?pending=true" : ""}`),
  decide: (sessionId: string, answers: Answers) =>
    http.post<WorkflowRun>(`/sessions/${sessionId}/decisions`, { answers }),
  ledger: (sessionId: string, versionId: string) =>
    http.get<LedgerEntry[]>(`/sessions/${sessionId}/versions/${versionId}/ledger`),
};

export const requirementsApi = {
  guidelines: (sessionId: string) => http.get<Guideline[]>(`/sessions/${sessionId}/guidelines`),
  addText: (sessionId: string, text: string, label?: string) =>
    http.post<Guideline>(`/sessions/${sessionId}/guidelines`, { text, label }),
  addUrl: (sessionId: string, url: string) => http.post<Guideline>(`/sessions/${sessionId}/guidelines`, { url }),
  addFile: (sessionId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return http.postForm<Guideline>(`/sessions/${sessionId}/guidelines/file`, form);
  },
  remove: (sessionId: string, guidelineId: string) =>
    http.delete(`/sessions/${sessionId}/guidelines/${guidelineId}`),
  sets: (sessionId: string) => http.get<RequirementSet[]>(`/sessions/${sessionId}/requirements`),
};

export const reviewsApi = {
  list: (sessionId: string) => http.get<ReviewSummary[]>(`/sessions/${sessionId}/reviews`),
  get: (sessionId: string, reviewId: string) => http.get<ReviewReport>(`/sessions/${sessionId}/reviews/${reviewId}`),
};

export const versionsApi = {
  list: (sessionId: string) => http.get<DocumentVersion[]>(`/sessions/${sessionId}/versions`),
  report: (sessionId: string, versionId: string) =>
    http.get<ValidationReport>(`/sessions/${sessionId}/versions/${versionId}/report`),
  text: async (sessionId: string, versionId: string, name: VersionFileName): Promise<string> => {
    const response = await fetch(versionsApi.fileUrl(sessionId, versionId, name));
    if (!response.ok) throw new Error(`Could not load ${name}`);
    return response.text();
  },
  recompile: (sessionId: string, latexSource: string, baseVersionId?: string) =>
    http.post<RecompileResponse>(`/sessions/${sessionId}/versions`, {
      latex_source: latexSource,
      base_version_id: baseVersionId,
    }),
  fileUrl: (sessionId: string, versionId: string, name: VersionFileName, download = false) =>
    apiUrl(`/sessions/${sessionId}/versions/${versionId}/files/${name}${download ? "?download=true" : ""}`),
  docxUrl: (sessionId: string, versionId: string) => apiUrl(`/sessions/${sessionId}/versions/${versionId}/docx`),
};
