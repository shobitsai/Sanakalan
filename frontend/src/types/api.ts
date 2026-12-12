/**
 * api.ts — Contracts of the backend API (mirrors the Pydantic models).
 * Keep in sync with backend/app/{journals,db,agent,validation,formatting}/models.
 */

// ── journals ─────────────────────────────────────────────────────────────
export interface ArticleTypeSummary {
  id: string;
  label: string;
  description: string;
  document_class: string;
}

export interface JournalSummary {
  id: string;
  name: string;
  publisher: string;
  description: string;
  version: string;
  source_url: string | null;
  default_article_type: string;
  article_types: ArticleTypeSummary[];
  document_class: string;
  columns: number;
  font_size_pt: number;
  citation_style: string;
}

export interface JournalChoice {
  journalId: string;
  articleType: string;
}

// ── sessions & chat ──────────────────────────────────────────────────────
export type SessionStatus = "idle" | "running" | "awaiting_input" | "completed" | "failed";

export interface Session {
  id: string;
  title: string;
  journal_id: string;
  article_type: string;
  status: SessionStatus;
  active_run_id: string | null;
  current_version_id: string | null;
  created_at: string;
  updated_at: string;
}

export type MessageRole = "user" | "assistant" | "event";

/** One content change the agent made: exactly one part of the paper, before → after. */
export interface ContentEdit {
  title?: string; // e.g. "Edited the abstract", "Added a new section “Limitations” after …" (absent in older messages)
  part: string; // e.g. "the abstract", "paragraph 2 of the “1 Introduction” section"
  instruction: string;
  before: string; // "" for something new
  after: string; // "" for something removed
  warnings?: string[]; // things to review: dropped or unknown citations, AI-written text, [TODO] placeholders
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: MessageRole;
  content: string;
  data: {
    questions?: Question[];
    version_id?: string;
    validation?: { passed: boolean; errors: number; warnings: number };
    warnings?: string[];
    error?: boolean;
    edits?: ContentEdit[];
    unchanged?: boolean; // the message asked for nothing doable — no new version
    [key: string]: unknown;
  };
  created_at: string;
}

// ── agent questions & live events ────────────────────────────────────────
export interface QuestionOption {
  id: string;
  label: string;
}

export interface Question {
  id: string;
  kind: "text" | "choice";
  prompt: string;
  reason: string;
  options: QuestionOption[];
  placeholder: string;
  recommended: string | null;
  allow_skip: boolean;
}

export type Answers = Record<string, string | null>;

/** stage / decisions: workflow runs (a stage started or finished · the run waits for decisions). */
export type WorkspaceEventType = "status" | "warning" | "questions" | "version" | "stage" | "decisions" | "done" | "error";

export interface WorkspaceEvent {
  type: WorkspaceEventType;
  message: string;
  data: Record<string, unknown>;
}

// ── versions ─────────────────────────────────────────────────────────────
export type VersionKind = "original" | "formatted" | "edited" | "revised" | "humanised" | "final";
export type VersionFileName = "pdf" | "tex" | "source" | "manuscript" | "report";

export interface ArtifactRef {
  bucket: string;
  key: string;
  content_type: string;
}

export interface DocumentVersion {
  id: string;
  session_id: string;
  number: number;
  kind: VersionKind;
  parent_id: string | null;
  journal_id: string;
  article_type: string;
  summary: string;
  artifacts: Partial<Record<VersionFileName, ArtifactRef>>;
  compiled: boolean | null;
  validation_passed: boolean | null;
  error_count: number | null;
  warning_count: number | null;
  created_by_stage: string | null; // workflow stage that produced it
  changed_sections: string[]; // parts that differ from its parent (impact analysis)
  created_at: string;
}

// ── validation ───────────────────────────────────────────────────────────
export type CheckCategory =
  | "build" | "layout" | "structure" | "front_matter" | "limits" | "citations" | "statements" | "content";

export interface CheckResult {
  check_id: string;
  category: CheckCategory;
  severity: "error" | "warning";
  passed: boolean;
  message: string;
  code: string | null;
  expected: string | null;
  actual: string | null;
  location: string | null;
  fix_hint: string | null;
}

export interface ValidationReport {
  journal_id: string;
  article_type: string;
  profile_version: string;
  version_id: string | null;
  passed: boolean;
  error_count: number;
  warning_count: number;
  results: CheckResult[];
  checked_at: string;
}

export interface LatexDiagnostics {
  errors: { message: string; line: number | null }[];
  missing_files: string[];
  undefined_citations: string[];
  undefined_references: string[];
  overfull_boxes: number;
  warnings: string[];
  page_count: number | null;
}

export interface RecompileResponse {
  version: DocumentVersion;
  compiled: boolean;
  summary: string;
  diagnostics: LatexDiagnostics;
  report: ValidationReport;
}

// ── workflow ─────────────────────────────────────────────────────────────
export type WorkflowStatus = "running" | "awaiting_input" | "completed" | "stopped" | "failed";
export type StageStatus = "pending" | "running" | "waiting" | "completed" | "skipped" | "failed";

export interface StageRecord {
  name: string;
  title: string;
  implemented: boolean; // false: a placeholder that passes the paper through
  phase: number | null;
  status: StageStatus;
  summary: string;
  version_id: string | null;
  runs: number;
  started_at: string | null;
  finished_at: string | null;
}

export interface WorkflowOptions {
  autopilot: boolean;
  humanisation: boolean;
  max_revision_rounds: number;
  /** The author's own requirements, e.g. "at most 12 pages". */
  instructions: string;
}

export interface WorkflowRun {
  id: string;
  session_id: string;
  status: WorkflowStatus;
  current_stage: string | null;
  options: WorkflowOptions;
  stages: StageRecord[];
  base_version_id: string | null;
  final_version_id: string | null;
  outcome: string;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export type DecisionKind = "choice" | "text" | "approve" | "review_diff";
export type DecisionStatus = "pending" | "answered" | "skipped" | "cancelled";

export interface Decision {
  id: string;
  session_id: string;
  run_id: string;
  key: string;
  stage: string;
  kind: DecisionKind;
  prompt: string;
  reason: string;
  options: { id: string; label: string; description: string }[];
  recommended: string | null;
  placeholder: string;
  allow_skip: boolean;
  autopilot: boolean;
  /** what the decision refers to; review_diff: part, before, after, reference, warnings (newline-separated) */
  context: Record<string, string>;
  status: DecisionStatus;
  answer: string | null;
  answered_by: "user" | "autopilot" | null;
  created_at: string;
  answered_at: string | null;
}

export type CheckFamily = "formatting" | "similarity" | "review" | "approval";

export interface LedgerEntry {
  id: string;
  version_id: string;
  check_family: CheckFamily;
  status: "passed" | "failed" | "skipped";
  summary: string;
  details: Record<string, unknown>;
  created_at: string;
}

// ── system ───────────────────────────────────────────────────────────────
export interface SystemInfo {
  name: string;
  version: string;
  environment: string;
  llm: { provider: string; model: string; chain?: string; fast_chain?: string };
  upload_formats: string[];
  journals: number;
  default_journal: { journal_id: string; article_type: string };
  compiler: {
    available: boolean;
    engines: string[];
    pandoc: boolean;
    classes: Record<string, boolean>;
    error: string | null;
  };
}

// ── requirements (Phase 3) ─────────────────────────────────────

/** A rule found in a guideline (or the author's requirements), with the sentence it comes from. */
export interface SourcedRule {
  setting: string;
  value: string | number | boolean | null;
  quote: string;
  origin: "guideline" | "user";
  source: string;
  source_id: string | null;
}

export interface Guideline {
  id: string;
  kind: "text" | "url" | "pdf";
  label: string;
  chars: number;
  excerpt: string;
  rules: SourcedRule[];
  notes: string[];
  created_at: string;
}

export interface Resolution {
  key: string;
  choice: string;
  summary: string;
  fingerprint: string;
}

/** What one workflow run agreed to follow (v1, v2, … per paper). */
export interface RequirementSet {
  id: string;
  session_id: string;
  run_id: string | null;
  number: number;
  journal_id: string;
  article_type: string;
  overrides: Record<string, unknown>;
  rules: SourcedRule[];
  resolutions: Resolution[];
  sources: string[];
  summary: string;
  created_at: string;
}

// ── LLM Council (Phase 4) ─────────────────────────────────────

export type IssueSeverity = "major" | "minor";

export interface ReviewSummary {
  id: string;
  version_id: string;
  run_id: string | null;
  available: boolean;
  overall: number | null;
  passed: boolean | null;
  headline: string;
  failed_criteria: string[];
  major_issues: number;
  issues: number;
  reviewers: number;
  created_at: string;
}

export interface ReviewerInfo {
  letter: string;
  model: string;
  status: "ok" | "no_cross_review" | "failed";
  confidence: number | null;
  note: string;
}

export interface CriterionResult {
  id: string;
  name: string;
  assessed_by: "council" | "formatting checks";
  score: number | null;
  scores: Record<string, number>;
  initial_scores: Record<string, number>;
  spread: number | null;
  passed: boolean | null;
  rationales: Record<string, string>;
  note: string;
}

export interface CouncilIssue {
  id: string;
  severity: IssueSeverity;
  criterion: string;
  section: string;
  problem: string;
  suggestion: string;
  evidence: string;
  evidence_found: boolean;
  raised_by: string[];
  confirmed_by: string[];
  rejected_by: string[];
  sources: string[];
}

export interface Disagreement {
  criterion: string;
  name: string;
  scores: Record<string, number>;
  explanation: string;
}

/** One LLM Council review of a paper version. */
export interface ReviewReport {
  id: string;
  session_id: string;
  version_id: string;
  run_id: string | null;
  rubric_version: string;
  available: boolean;
  overall: number | null;
  passed: boolean | null;
  pass_score: number;
  summary: string;
  criteria: CriterionResult[];
  strengths: string[];
  issues: CouncilIssue[];
  dismissed_issues: number;
  suggestions: string[];
  disagreements: Disagreement[];
  reviewers: ReviewerInfo[];
  synthesized_by: string;
  limitations: string[];
  usage: { input_tokens: number; output_tokens: number };
  created_at: string;
}
