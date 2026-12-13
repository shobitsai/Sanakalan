/** keys.ts — SWR cache keys in one place, so every mutation refreshes the right views. */

export const keys = {
  system: "system",
  journals: "journals",
  sessions: "sessions",
  session: (id: string) => ["session", id] as const,
  messages: (id: string) => ["messages", id] as const,
  versions: (id: string) => ["versions", id] as const,
  questions: (id: string) => ["questions", id] as const,
  workflow: (id: string) => ["workflow", id] as const,
  decisions: (id: string) => ["decisions", id] as const,
  decisionLog: (id: string) => ["decision-log", id] as const,
  guidelines: (id: string) => ["guidelines", id] as const,
  requirements: (id: string) => ["requirements", id] as const,
  reviews: (id: string) => ["reviews", id] as const,
  ledger: (sessionId: string, versionId: string) => ["ledger", sessionId, versionId] as const,
  review: (sessionId: string, reviewId: string) => ["review", sessionId, reviewId] as const,
  report: (sessionId: string, versionId: string) => ["report", sessionId, versionId] as const,
  tex: (sessionId: string, versionId: string) => ["tex", sessionId, versionId] as const,
};
