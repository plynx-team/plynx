import { createContext, useContext, useState, type Dispatch, type SetStateAction } from "react";

export type StageFormDraft = {
  fields: Record<string, { value: unknown; raw?: string }>;
  errors: Record<string, string>;
  error: string;
  busy: boolean;
  uploadCount: number;
};

export type CheckpointDraft = {
  answers: Record<string, { selected: string[]; freeform: string }>;
  typed?: { hasValue: boolean; value: unknown; raw?: string };
  fields?: Record<string, string>;
  busy: boolean;
  error: string | null;
};

type Drafts = { gate: StageFormDraft; checkpoint: CheckpointDraft };
export type RunActionDrafts = { [K in keyof Drafts]?: Record<string, Drafts[K]> };
export const RunActionDraftContext = createContext<{
  drafts: RunActionDrafts;
  setDrafts: Dispatch<SetStateAction<RunActionDrafts>>;
} | null>(null);

export function useRunActionDraft<K extends keyof Drafts>(
  kind: K, key: string | undefined, initial: Drafts[K],
): [Drafts[K], (update: (draft: Drafts[K]) => Drafts[K]) => void] {
  const store = useContext(RunActionDraftContext);
  const [local, setLocal] = useState(initial);
  if (!store || !key) return [local, setLocal];

  return [
    store.drafts[kind]?.[key] ?? initial,
    update => store.setDrafts(previous => ({
      ...previous,
      [kind]: { ...previous[kind], [key]: update(previous[kind]?.[key] ?? initial) },
    })),
  ];
}
