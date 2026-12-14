export type Citation = {
  source_url: string;
  doc_id: string;
  chunk_id: string;
  retrieved_at: string;
};

export type Analytics = {
  rows: Record<string, unknown>[];
  sql: string;
  snapshot_id: string;
  coverage: string;
  bytes_processed?: number | null;
};

export type ChatResponse = {
  answer: string;
  citations: Citation[];
  analytics: Analytics | null;
  route: string | null;
  trajectory: string[];
  proposal_id: string | null;
  status: string | null;
  session_id: string;
  trace_id: string;
};

export type Turn =
  | { role: "user"; text: string }
  | { role: "assistant"; reply: ChatResponse }
  | { role: "error"; code: string; traceId?: string };
