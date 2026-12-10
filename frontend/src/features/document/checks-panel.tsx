"use client";

import { CircleAlert, CircleCheck, ListChecks, TriangleAlert } from "lucide-react";
import { useState } from "react";

import { EmptyState } from "@/components/common/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { useVersionReport } from "@/hooks/use-version-content";
import type { CheckCategory, CheckResult, DocumentVersion } from "@/types/api";

const CATEGORY_LABEL: Record<CheckCategory, string> = {
  build: "Build", layout: "Layout", structure: "Structure", front_matter: "Front matter",
  limits: "Limits", citations: "Citations", statements: "Statements", content: "Content",
};

function ResultRow({ result }: { result: CheckResult }) {
  const Icon = result.passed ? CircleCheck : result.severity === "error" ? CircleAlert : TriangleAlert;
  return (
    <li className="flex gap-3 py-2.5">
      <Icon className={`mt-0.5 size-4 shrink-0 ${result.passed ? "text-muted-foreground" : ""}`} />
      <div className="min-w-0 space-y-0.5 text-sm">
        <p className={result.passed ? "text-muted-foreground" : "font-medium"}>{result.message}</p>
        {(result.expected || result.actual) && !result.passed && (
          <p className="font-mono text-xs text-muted-foreground">
            {result.expected && <>expected {result.expected}</>}
            {result.expected && result.actual && " · "}
            {result.actual && <>found {result.actual}</>}
          </p>
        )}
        {result.fix_hint && !result.passed && <p className="text-xs text-muted-foreground">→ {result.fix_hint}</p>}
      </div>
    </li>
  );
}

/** The validation report of exactly this version, failures first. */
export function ChecksPanel({ sessionId, version }: { sessionId: string; version: DocumentVersion }) {
  const { data: report, isLoading } = useVersionReport(sessionId, version);
  const [showPassed, setShowPassed] = useState(false);

  if (!version.artifacts.report) {
    return version.kind === "final"
      ? <EmptyState icon={<ListChecks />} title="Approved final version" description="An exact copy of the version you approved — its checks are on that version." />
      : <EmptyState icon={<ListChecks />} title="Not validated" description="The original upload is checked once the agent formats it." />;
  }
  if (isLoading || !report) return <div className="space-y-3 p-4">{[1, 2, 3].map((i) => <Skeleton key={i} className="h-10" />)}</div>;

  const failures = report.results.filter((r) => !r.passed);
  const passed = report.results.filter((r) => r.passed);
  const categories = [...new Set(failures.map((r) => r.category))];

  return (
    <div className="scrollbar-thin h-full overflow-y-auto p-4">
      <div className="mb-4 rounded-xl border p-4">
        <p className="flex items-center gap-2 text-sm font-medium">
          {report.passed ? <CircleCheck className="size-4" /> : <CircleAlert className="size-4" />}
          {report.passed ? "All required checks pass" : `${report.error_count} requirement(s) not met`}
        </p>
        <p className="mt-1 font-mono text-xs text-muted-foreground">
          {report.journal_id} · {report.article_type} · rules v{report.profile_version} · {report.warning_count} suggestion(s)
        </p>
      </div>
      {categories.map((category) => (
        <section key={category} className="mb-2">
          <h3 className="font-mono text-[11px] tracking-wide text-muted-foreground uppercase">{CATEGORY_LABEL[category]}</h3>
          <ul className="divide-y">{failures.filter((r) => r.category === category).map((r, i) => <ResultRow key={i} result={r} />)}</ul>
        </section>
      ))}
      <button type="button" onClick={() => setShowPassed(!showPassed)} className="mt-2 text-xs text-muted-foreground underline-offset-2 hover:underline">
        {showPassed ? "Hide" : "Show"} {passed.length} passed checks
      </button>
      {showPassed && <ul className="divide-y">{passed.map((r, i) => <ResultRow key={i} result={r} />)}</ul>}
    </div>
  );
}
