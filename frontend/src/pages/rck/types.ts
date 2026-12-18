export interface ProjectData {
  inn?: string;
  started_on?: string | null;
  head_position?: string;
  head_name?: string;
  pm_position?: string;
  pm_name?: string;
  team?: string[];
  goals?: string;
  baseline?: string;
}

export interface Project {
  id: number;
  name: string;
  enterprise: string;
  flow: string;
  data: ProjectData;
  owner_name: string | null;
  can_edit: boolean;
  created_at: string;
}

export interface DocumentRow {
  id: number;
  type: string;
  name: string;
  stage: string;
  number: string;
  date: string | null;
  status: "draft" | "approved";
  version: number | null;
  /** Номер цикла улучшений, если документ относится к циклу. */
  cycle: string | null;
  gaps: number;
}

export interface ProjectDetail extends Project {
  documents: DocumentRow[];
}

export type Row = Record<string, string>;

export interface Column {
  key: string;
  label: string;
  type: "text" | "number" | "blank";
  required: boolean;
  formula: string | null;
  width: number;
}

export interface Field {
  key: string;
  label: string;
  type: "text" | "date" | "list" | "number" | "choice" | "table";
  required: boolean;
  source_key: string | null;
  options: string[];
  columns: Column[];
}

export type Value = string | string[] | Row[];

export interface DocType {
  id: string;
  name: string;
  /** Номер пункта в перечне документов проекта. */
  order: number;
  output: "docx" | "xlsx" | "pptx" | "map";
  /** Есть регистрационный номер. */
  numbered: boolean;
  results: { key: string; label: string }[];
  stage: string;
  source: string | null;
  fields: Field[];
  blocks: { key: string; label: string; numbered: boolean }[];
  checklist: { id: string; text: string; source: string | null }[];
}

export type CheckResult = "yes" | "no" | "unclear" | "unconfirmed";

export interface RckVersion {
  version: number;
  author_name: string | null;
  body: Record<string, string[]>;
  checks: { items?: { id: string; result: CheckResult; quote: string; comment: string }[]; truncated?: boolean };
  meta: {
    sources?: { kind: "methodical" | "commission_report"; norm: string; quote: string }[];
    fallback?: string[];
    kept?: string[];
    manual?: string[]; // разделы, написанные человеком
    sources_version?: number;
    model_name?: string;
  };
  created_at: string;
}

export interface RckDocument {
  id: number;
  project_id: number;
  project_name: string;
  type: string;
  name: string;
  verified: boolean;
  number: string;
  date: string | null;
  fields: Record<string, Value>;
  values: Record<string, Value>;
  /** Поле карточки → более ранний документ, из которого взято значение. */
  inherited: Record<string, string>;
  status: "draft" | "approved";
  can_edit: boolean;
  can_approve: boolean;
  body: Record<string, string[]>;
  versions: RckVersion[];
  review: {
    missing: string[];
    placeholders: string[];
    facts: { kind: string; fragment: string; context: string }[];
    rules: { id: string; text: string; ok: boolean | null }[];
    recommendations: string[];
  };
  materials: { methodical: boolean; commission_report: boolean };
  job: { kind: "rck_draft" | "rck_check"; status: "queued" | "running" | "done" | "failed"; error: string | null } | null;
  /** Отпечаток содержания: утверждается ровно то, что на экране. */
  digest: string;
}

/** Список в форме — по одному пункту в строке. */
export const toLines = (s?: string) => (s ?? "").split("\n").map((x) => x.trim()).filter(Boolean);

export const asRows = (v?: Value): Row[] => (Array.isArray(v) ? v.filter((x): x is Row => typeof x === "object") : []);
