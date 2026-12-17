export type Range = "1h" | "24h" | "7d" | "30d";

export interface TraceRow {
  id: string;
  created_at: string;
  path: "managed" | "observe";
  source: string;
  operation: string;
  session_id: string | null;
  user_id: string | null;
  team: string | null;
  project: string | null;
  agent: string | null;
  task: string | null;
  requested_model: string | null;
  model: string | null;
  provider: string | null;
  status: "success" | "error" | "blocked";
  outcome: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  latency_ms: number;
  route_rule: string | null;
  policy_count: number;
  tool_count: number;
}

export interface PolicyAction {
  policy: string;
  action: string;
  mode: string;
  stage?: string;
  reason?: string;
  rule_type?: string;
  details?: Record<string, unknown>;
}

export interface Span {
  id: string;
  name: string;
  kind: string;
  start_time: string;
  duration_ms: number;
  status: string;
  attributes: Record<string, unknown>;
}

export interface ChatMessage {
  role: string;
  content: unknown;
}

export interface TraceDetail extends TraceRow {
  error: string | null;
  score: number | null;
  ttft_ms: number | null;
  route_reason: string | null;
  input: ChatMessage[];
  output: string | null;
  tool_calls: { id?: string; name?: string; arguments?: unknown }[];
  policy_actions: PolicyAction[];
  metadata: Record<string, unknown>;
  spans: Span[];
}

export interface LiveEvent {
  type: "trace";
  id: string;
  created_at: string;
  path: string;
  user_id: string | null;
  team: string | null;
  agent: string | null;
  session_id: string | null;
  model: string | null;
  status: string;
  latency_ms: number;
  cost_usd: number;
  total_tokens: number;
  policy_actions: { policy: string; action: string; mode: string }[];
}

export interface Overview {
  range: Range;
  totals: {
    requests: number;
    cost_usd: number;
    tokens: number;
    avg_latency_ms: number;
    p95_latency_ms: number;
    error_rate: number;
    blocked: number;
    success_rate: number;
    interventions: number;
    satisfaction: number | null;
    active_sessions: number;
    active_agents: number;
    active_users: number;
  };
  paths: Record<string, number>;
  status: Record<string, number>;
  series: { t: string; requests: number; cost: number; errors: number; blocked: number }[];
  top_models: UsageRow[];
}

export interface UsageRow {
  key: string;
  requests: number;
  cost_usd: number;
  share: number;
  prompt_tokens: number;
  completion_tokens: number;
  avg_latency_ms: number;
  errors: number;
  blocked: number;
}

export interface SessionRow {
  session_id: string;
  started_at: string;
  last_seen: string;
  active: boolean;
  requests: number;
  cost_usd: number;
  tokens: number;
  user_id: string | null;
  agent: string | null;
  team: string | null;
  project: string | null;
  errors: number;
  blocked: number;
}

export interface AgentRow {
  agent: string;
  requests: number;
  sessions: number;
  cost_usd: number;
  avg_latency_ms: number;
  last_seen: string;
  active: boolean;
  success_rate: number;
}

export interface ModelPerf {
  model: string;
  requests: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  avg_ttft_ms: number | null;
  error_rate: number;
  blocked: number;
  cost_usd: number;
  cost_per_1k_tokens: number;
  avg_cost_per_request: number;
  satisfaction: number | null;
  eval_score: number | null;
}

export interface ModelEndpoint {
  id: number;
  name: string;
  litellm_model: string;
  provider: string;
  api_base: string | null;
  api_key_env: string | null;
  is_private: boolean;
  region: string | null;
  input_cost_per_mtok: number;
  output_cost_per_mtok: number;
  quality: number;
  context_window: number;
  tags: string[];
  enabled: boolean;
  available: boolean;
}

export interface RoutingRule {
  id?: number;
  name: string;
  description: string | null;
  priority: number;
  enabled: boolean;
  match: {
    tasks?: string[];
    teams?: string[];
    projects?: string[];
    agents?: string[];
    users?: string[];
    requested_models?: string[];
    min_tokens?: number;
    max_tokens?: number;
    keywords?: string[];
  };
  strategy: string;
  params: {
    target?: string;
    candidates?: string[];
    min_quality?: number;
    private_only?: boolean;
    fallbacks?: string[];
    require_tags?: string[];
  };
}

export interface Policy {
  id?: number;
  name: string;
  description: string | null;
  enabled: boolean;
  priority: number;
  stage: "pre" | "post";
  mode: "enforce" | "monitor";
  rule_type: string;
  params: Record<string, unknown>;
  action: string;
  action_params: Record<string, unknown>;
  scope: Record<string, string[]>;
}

export interface AuditEntry {
  id: number;
  created_at: string;
  event_type: string;
  action: string;
  mode: string | null;
  actor: string | null;
  trace_id: string | null;
  policy_id: number | null;
  policy_name: string | null;
  subject: Record<string, string | null>;
  details: Record<string, unknown>;
}

export interface Dataset {
  id: number;
  name: string;
  description: string | null;
  created_at: string;
  items: number;
}

export interface EvalRun {
  id: number;
  name: string;
  dataset_id: number;
  models: string[];
  scorers: string[];
  judge_model: string | null;
  status: "queued" | "running" | "done" | "failed";
  progress: number;
  summary: Record<
    string,
    { items: number; errors: number; scores: Record<string, number>; overall: number | null; avg_latency_ms: number | null; total_cost_usd: number }
  >;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}
