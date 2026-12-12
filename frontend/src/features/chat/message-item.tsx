"use client";

import { CircleHelp, Info, TriangleAlert } from "lucide-react";

import { LogoMark } from "@/components/common/logo";
import { RichText } from "@/components/common/rich-text";
import { EditDiffs } from "@/features/chat/edit-diffs";
import { answerQAs, decisionQA, messageDecisions, QAList } from "@/features/chat/qa-list";
import { VersionChip } from "@/features/chat/version-chip";
import type { Answers, ChatMessage, Decision, DocumentVersion, Question } from "@/types/api";

interface Props {
  message: ChatMessage;
  versions: DocumentVersion[];
  /** every workflow decision of the session (asked and answered) */
  decisions: Decision[];
  /** every question the formatting agent asked in this chat, by id */
  questions: Map<string, Question>;
}

export function MessageItem({ message, versions, decisions, questions }: Props) {
  const { role, content, data } = message;
  const asked = messageDecisions(message, decisions).map(decisionQA);

  if (role === "user") {
    const answered = data.answers ? answerQAs(data.answers as Answers, questions) : asked;
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] space-y-2 rounded-2xl bg-muted px-4 py-2.5 text-sm">
          <p className="whitespace-pre-wrap">{content}</p>
          <QAList items={answered} />
        </div>
      </div>
    );
  }

  if (role === "event") {
    return (
      <div className="flex gap-2.5 text-xs text-muted-foreground">
        <Info className="mt-0.5 size-3.5 shrink-0" />
        <div className="space-y-1.5">
          <p>{content}</p>
          {data.warnings?.map((warning) => (
            <p key={warning} className="flex items-center gap-1.5"><TriangleAlert className="size-3" /> {warning}</p>
          ))}
          {data.version_id && <VersionChip versionId={data.version_id} versions={versions} validation={data.validation} />}
        </div>
      </div>
    );
  }

  return (
    <div className="flex gap-3">
      <LogoMark className="mt-0.5 size-5" />
      <div className="min-w-0 flex-1 space-y-2.5">
        <RichText text={content} />
        {data.edits && data.edits.length > 0 && <EditDiffs edits={data.edits} />}
        <QAList items={asked} />
        {data.questions && data.questions.length > 0 && (
          <ul className="space-y-1 text-xs text-muted-foreground">
            {data.questions.map((question) => (
              <li key={question.id} className="flex gap-1.5"><CircleHelp className="mt-0.5 size-3 shrink-0" /> {question.prompt}</li>
            ))}
          </ul>
        )}
        {data.version_id && <VersionChip versionId={data.version_id} versions={versions} validation={data.validation} />}
      </div>
    </div>
  );
}
