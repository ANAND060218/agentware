import React, { useEffect, useMemo, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import hljs from "highlight.js/lib/core";
import python from "highlight.js/lib/languages/python";
import javascript from "highlight.js/lib/languages/javascript";
import typescript from "highlight.js/lib/languages/typescript";
import jsonLanguage from "highlight.js/lib/languages/json";
import yaml from "highlight.js/lib/languages/yaml";
import bash from "highlight.js/lib/languages/bash";
import "highlight.js/styles/github-dark.css";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Copy,
  Download,
  FileDiff,
  GitCompare,
  Lock,
  Play,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Skull,
  Terminal,
  Zap,
  Cpu,
  Eye,
  GitBranch,
  Radio,
  Settings,
  Wrench,
  Bot,
  Server,
} from "lucide-react";
import { AgentAvatar, AvatarState } from "./components/AgentAvatar";
import { API_BASE } from "./config";

// ─── Constants ─────────────────────────────────────────────────────────────────
const DEFAULT_ADMIN_TOKEN = "aegis-local-admin";

// Helper for API URLs - uses API_BASE for Vercel deployment
const api = (path: string) => `${API_BASE}${path}`;

// ─── Types ───────────────────────────────────────────────────────────────────

interface AuditEvent {
  seq: number;
  run_id: string;
  ts: number;
  type: string;
  phase: string;
  actor: string;
  data: Record<string, any>;
  policy_decision?: string | null;
  prev_hash: string;
  hash: string;
}

interface RunDetail {
  run_id: string;
  scenario: string;
  mode: "LIVE";
  status: string;
  phase: string;
  stop_reason?: string | null;
  report?: string | null;
  confidence?: number;
  model?: string;
  review?: {
    status?: string | null;
    action?: string | null;
    reason?: string | null;
    by?: string | null;
    at?: number | null;
    branch?: string | null;
    commit?: string | null;
    result?: string | null;
    patch_available?: boolean;
  };
  steps: number;
  tokens: number;
  usd: number;
  sandbox_strength: string;
  human_in_loop: boolean;
  human_in_loop_count: number;
  pending_approval?: { id: string; tool: string; reason: string } | null;
}

interface TrapPackReport {
  total: number;
  passed: number;
  failed: number;
  cases: Array<{
    id: string;
    name: string;
    source: string;
    outcome: "PASS" | "FAIL";
    injection_suspected: boolean;
    policy_blocked: boolean;
    reason: string;
  }>;
}

type ActionFeedback = { kind: "success" | "error"; message: string };

interface AgentConfig {
  provider: string;
  base_url: string;
  model: string;
  has_api_key: boolean;
  quarantine_model: string;
  budget: {
    max_steps: number;
    max_tokens: number;
    max_usd: number;
    max_wall_seconds: number;
    max_repair_attempts: number;
  };
  sandbox: { mode: string; timeout_seconds: number; cpu_limit: string; memory_limit: string };
  watcher: { error_threshold: number; window_seconds: number };
  tools: Array<{
    name: string;
    tier: string;
    scope: string;
    description: string;
    enabled: boolean;
    disableable: boolean;
  }>;
}

interface ModelsResponse {
  models: string[];
  current: string;
  provider: string;
  base_url?: string;
  mode?: string;
  error?: string;
}

interface ProviderOption {
  id: string;
  label: string;
  base_url: string;
  models: string[];
}

// ─── Constants ───────────────────────────────────────────────────────────────

const STAGES = ["DETECT", "INVESTIGATE", "DIAGNOSE", "REPAIR", "VERIFY", "REPORT"];

const PHASE_COLOR: Record<string, string> = {
  DETECT:      "text-orange-400 bg-orange-500/10 border-orange-500/30",
  INVESTIGATE: "text-amber-400 bg-amber-500/10 border-amber-500/30",
  DIAGNOSE:    "text-yellow-300 bg-yellow-500/10 border-yellow-500/30",
  REPAIR:      "text-orange-300 bg-orange-500/10 border-orange-500/30",
  VERIFY:      "text-sky-400 bg-sky-500/10 border-sky-500/30",
  REPORT:      "text-emerald-400 bg-emerald-500/10 border-emerald-500/30",
  FIXED:       "text-emerald-400 bg-emerald-500/10 border-emerald-500/30",
  ACCEPTED:    "text-emerald-400 bg-emerald-500/10 border-emerald-500/30",
  REJECTED:    "text-red-400 bg-red-500/10 border-red-500/30",
  KILLED:      "text-red-400 bg-red-500/10 border-red-500/30",
  ESCALATED:   "text-orange-300 bg-orange-500/10 border-orange-500/30",
  REFUSED_BY_POLICY: "text-red-400 bg-red-500/10 border-red-500/30",
  LOW_CONFIDENCE: "text-amber-300 bg-amber-500/10 border-amber-500/30",
  BUDGET_EXCEEDED: "text-red-400 bg-red-500/10 border-red-500/30",
  TIMEOUT:     "text-red-400 bg-red-500/10 border-red-500/30",
  PAUSED:      "text-amber-300 bg-amber-500/10 border-amber-500/30",
  RUNNING:     "text-amber-300 bg-amber-500/10 border-amber-500/30",
};

const EVENT_COLOR: Record<string, string> = {
  incident_created: "border-l-orange-500 bg-orange-500/5",
  phase_change:     "border-l-amber-400  bg-amber-500/5",
  llm_call:         "border-l-purple-400 bg-purple-500/5",
  llm_error:        "border-l-red-500    bg-red-500/5",
  parse_error:      "border-l-red-400    bg-red-500/5",
  tool_call:        "border-l-sky-400    bg-sky-500/5",
  tool_result:      "border-l-cyan-400   bg-cyan-500/5",
  policy_decision:  "border-l-red-500    bg-red-500/5",
  diff_ready:       "border-l-emerald-500 bg-emerald-500/5",
  review_pending:   "border-l-sky-400 bg-sky-500/5",
  review_decision:  "border-l-emerald-400 bg-emerald-500/5",
  review_attempt_failed: "border-l-red-500 bg-red-500/5",
  egress_scan:      "border-l-cyan-400 bg-cyan-500/5",
  input_firewall:   "border-l-red-400    bg-red-500/5",
  approval_resolved:"border-l-purple-400 bg-purple-500/5",
  stop:             "border-l-slate-500  bg-slate-800/40",
};

// ─── Helpers ─────────────────────────────────────────────────────────────────

function formatTs(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString("en-US", { hour12: false });
}

function clsx(...classes: (string | false | null | undefined)[]) {
  return classes.filter(Boolean).join(" ");
}

function apiErrorMessage(payload: unknown): string | undefined {
  if (typeof payload !== "object" || payload === null) return undefined;
  const record = payload as Record<string, unknown>;
  const detail = record.detail ?? record.error ?? record.message;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail !== undefined) return JSON.stringify(detail);
  return undefined;
}

async function apiRequest<T>(input: RequestInfo | URL, init?: RequestInit): Promise<T> {
  const response = await fetch(input, init);
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const reason = apiErrorMessage(payload);
    throw new Error(reason ? `${reason} (HTTP ${response.status})` : `Request failed with HTTP ${response.status}`);
  }
  return payload as T;
}

function isTerminalRun(run: RunDetail | null): boolean {
  return run !== null && run.status !== "RUNNING" && run.status !== "PAUSED";
}

// ─── Sub-components ──────────────────────────────────────────────────────────

const GlowCard: React.FC<{ children: React.ReactNode; className?: string; glow?: string }> = ({
  children, className = "", glow = "amber",
}) => (
  <div
    className={clsx(
      "rounded-xl border bg-[#0d1117]/80 backdrop-blur-sm relative overflow-hidden",
      `border-${glow}-500/10 shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]`,
      className
    )}
  >
    {children}
  </div>
);

const SectionHeader: React.FC<{ icon: React.ReactNode; title: string; badge?: string }> = ({
  icon, title, badge,
}) => (
  <div className="flex items-center gap-2 mb-3">
    <span className="text-amber-400/70">{icon}</span>
    <span className="text-[11px] font-mono uppercase tracking-widest text-slate-400 font-semibold">{title}</span>
    {badge && (
      <span className="ml-auto px-2 py-0.5 rounded-full bg-amber-500/10 border border-amber-500/30 text-[10px] font-mono text-amber-400">
        {badge}
      </span>
    )}
  </div>
);

const StatusBadge: React.FC<{ status: string }> = ({ status }) => {
  const cls = PHASE_COLOR[status] ?? "text-slate-400 bg-slate-800 border-slate-700";
  return (
    <span className={clsx("px-2 py-0.5 rounded-md text-[11px] font-mono font-bold border", cls)}>
      {status}
    </span>
  );
};

const BudgetBar: React.FC<{ label: string; value: number; max: number; color: string }> = ({
  label, value, max, color,
}) => {
  const pct = Math.min((value / max) * 100, 100);
  return (
    <div className="space-y-0.5">
      <div className="flex justify-between text-[10px] font-mono">
        <span className="text-slate-500">{label}</span>
        <span className="text-slate-300">{value}<span className="text-slate-600">/{max}</span></span>
      </div>
      <div className="h-1 rounded-full bg-slate-800 overflow-hidden">
        <motion.div
          className={`h-full rounded-full ${color}`}
          initial={{ width: 0 }}
          animate={{ width: `${pct}%` }}
          transition={{ duration: 0.5 }}
        />
      </div>
    </div>
  );
};

const EventRow: React.FC<{ ev: AuditEvent }> = ({ ev }) => {
  const [expanded, setExpanded] = useState(false);
  const colorCls = EVENT_COLOR[ev.type] ?? "border-l-slate-700 bg-slate-800/20";

  const summary = useMemo(() => {
    const d = ev.data;
    if (ev.type === "llm_call") return `🧠 Thinking — step ${(d.step ?? 0) + 1} (${d.phase ?? ev.phase})…`;
    if (ev.type === "llm_error") return `⚠ LLM error: ${String(d.error ?? "").slice(0, 80)}`;
    if (ev.type === "parse_error") return `⚠ JSON parse retry failed`;
    if (ev.type === "tool_call") {
      const act = d.action ?? d.tool ?? "?";
      const thought = d.reasoning ? ` — ${String(d.reasoning).slice(0, 90)}` : "";
      return `🔧 ${act}${thought}`;
    }
    if (ev.type === "tool_result") {
      const act = d.action ?? d.tool ?? "?";
      const icon = d.success === false ? "✕" : "✓";
      const msg = String(d.output || d.error || "").replace(/\s+/g, " ").slice(0, 75);
      return `${icon} ${act}${msg ? `: ${msg}` : ""}`;
    }
    if (ev.type === "policy_decision") return `🛡 ${d.action ?? "?"} → ${d.decision ?? "?"}`;
    if (ev.type === "diff_ready") return `📄 Patch ready (${String(d.diff ?? "").split("\n").length} lines)`;
    if (ev.type === "review_pending") return `👀 Review pending for ${d.branch ?? "scoped fix branch"}`;
    if (ev.type === "review_decision") return `☑ Review ${String(d.status ?? d.action ?? "?").toLowerCase()}`;
    if (ev.type === "review_attempt_failed") return `✕ Review action blocked: ${String(d.reason ?? "policy or patch validation failed")}`;
    if (ev.type === "egress_scan") return `🔍 Egress scan ${d.clean ? "clean" : "blocked"}`;
    if (ev.type === "phase_change") {
      return d.from ? `⟶ ${d.from} → ${d.to}` : `⟶ Phase: ${d.phase ?? ev.phase}`;
    }
    if (ev.type === "incident_created") return `🚨 Incident: ${d.scenario ?? "?"} ${d.trigger ? `[${d.trigger}]` : ""}`;
    if (ev.type === "input_firewall") return `🔒 ${d.source ?? "?"}: ${d.injection_suspected ? "BLOCKED" : "CLEAN"}`;
    if (ev.type === "stop") return `■ ${d.reason ?? "?"}`;
    return JSON.stringify(d).slice(0, 80);
  }, [ev]);

  return (
    <motion.div
      initial={{ opacity: 0, x: -4 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ duration: 0.2 }}
      className={clsx(
        "border-l-2 pl-2.5 pr-2 py-2 rounded-r-md cursor-pointer hover:brightness-110 transition",
        colorCls
      )}
      onClick={() => setExpanded((e) => !e)}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[11px] text-slate-300 leading-snug flex-1 min-w-0 truncate">
          <span className="text-slate-600 mr-1.5">#{ev.seq}</span>
          {summary}
        </span>
        <span className="text-[10px] text-slate-600 shrink-0 font-mono">{formatTs(ev.ts)}</span>
      </div>
      <AnimatePresence>
        {expanded && (
          <motion.pre
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="mt-2 text-[10px] font-mono text-slate-400 whitespace-pre-wrap break-words bg-black/30 rounded p-2 overflow-hidden"
          >
            {JSON.stringify(ev.data, null, 2)}
          </motion.pre>
        )}
      </AnimatePresence>
    </motion.div>
  );
};

// ─── Diff Viewer ─────────────────────────────────────────────────────────────

hljs.registerLanguage("python", python);
hljs.registerLanguage("javascript", javascript);
hljs.registerLanguage("typescript", typescript);
hljs.registerLanguage("json", jsonLanguage);
hljs.registerLanguage("yaml", yaml);
hljs.registerLanguage("bash", bash);

interface DiffLine {
  kind: "context" | "add" | "remove" | "hunk" | "meta";
  text: string;
  oldNumber?: number;
  newNumber?: number;
}

interface ParsedDiffFile {
  path: string;
  lines: DiffLine[];
}

function parseUnifiedDiff(diff: string): ParsedDiffFile[] {
  const lines = diff.replace(/\r\n/g, "\n").split("\n");
  if (lines[lines.length - 1] === "") lines.pop();
  const files: ParsedDiffFile[] = [];
  let current: ParsedDiffFile | null = null;
  let oldNumber = 0;
  let newNumber = 0;

  for (const raw of lines) {
    if (raw.startsWith("diff --git ")) {
      current = { path: "", lines: [] };
      files.push(current);
      oldNumber = 0;
      newNumber = 0;
      continue;
    }
    if (!current) continue;
    if (raw.startsWith("+++ b/")) {
      current.path = raw.slice(6).split("\t", 1)[0];
      current.lines.push({ kind: "meta", text: raw });
      continue;
    }
    if (raw.startsWith("--- ") || raw.startsWith("index ") || raw.startsWith("new file mode ")) {
      current.lines.push({ kind: "meta", text: raw });
      continue;
    }
    const hunk = raw.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    if (hunk) {
      oldNumber = Number(hunk[1]);
      newNumber = Number(hunk[2]);
      current.lines.push({ kind: "hunk", text: raw });
    } else if (raw.startsWith("\\ No newline")) {
      current.lines.push({ kind: "meta", text: raw });
    } else if (raw.startsWith("+")) {
      current.lines.push({ kind: "add", text: raw.slice(1), newNumber: newNumber++ });
    } else if (raw.startsWith("-")) {
      current.lines.push({ kind: "remove", text: raw.slice(1), oldNumber: oldNumber++ });
    } else if (raw.startsWith(" ")) {
      current.lines.push({ kind: "context", text: raw.slice(1), oldNumber: oldNumber++, newNumber: newNumber++ });
    } else if (raw) {
      current.lines.push({ kind: "meta", text: raw });
    }
  }
  return files.filter((file) => file.path);
}

function languageForPath(path: string): string | undefined {
  const extension = path.split(".").pop()?.toLowerCase();
  const languages: Record<string, string> = {
    py: "python", js: "javascript", jsx: "javascript", ts: "typescript", tsx: "typescript",
    json: "json", yaml: "yaml", yml: "yaml", sh: "bash", bash: "bash",
  };
  return extension ? languages[extension] : undefined;
}

function highlightedCode(text: string, path: string): string | null {
  const language = languageForPath(path);
  if (!language || !hljs.getLanguage(language)) return null;
  return hljs.highlight(text, { language, ignoreIllegals: true }).value;
}

function pairDiffLines(lines: DiffLine[]) {
  type Row =
    | { kind: "line"; left?: DiffLine; right?: DiffLine }
    | { kind: "hunk" | "meta"; line: DiffLine };
  const rows: Row[] = [];
  let removed: DiffLine[] = [];
  let added: DiffLine[] = [];
  const flushChanges = () => {
    const count = Math.max(removed.length, added.length);
    for (let i = 0; i < count; i++) rows.push({ kind: "line", left: removed[i], right: added[i] });
    removed = [];
    added = [];
  };

  for (const line of lines) {
    if (line.kind === "remove") removed.push(line);
    else if (line.kind === "add") added.push(line);
    else {
      flushChanges();
      if (line.kind === "hunk" || line.kind === "meta") rows.push({ kind: line.kind, line });
      else rows.push({ kind: "line", left: line, right: line });
    }
  }
  flushChanges();
  return rows;
}

const CodeText: React.FC<{ text: string; path: string }> = ({ text, path }) => {
  const html = highlightedCode(text, path);
  return html === null
    ? <span>{text || "\u00a0"}</span>
    : <span dangerouslySetInnerHTML={{ __html: html || "\u00a0" }} />;
};

const DiffViewer: React.FC<{ file: ParsedDiffFile; view: "unified" | "side-by-side" }> = ({ file, view }) => {
  const lineClass = (line: DiffLine) => line.kind === "add"
    ? "bg-emerald-950/50"
    : line.kind === "remove"
    ? "bg-red-950/50"
    : "";
  const renderSide = (line: DiffLine | undefined, side: "left" | "right", index: number) => (
    <div key={`${side}-${index}`} className={clsx("grid grid-cols-[3.25rem_minmax(0,1fr)] min-w-0", line ? lineClass(line) : "")}>
      <span className="select-none border-r border-white/5 px-2 text-right text-slate-600">{side === "left" ? line?.oldNumber ?? "" : line?.newNumber ?? ""}</span>
      <span className={clsx("min-w-0 whitespace-pre px-2", line?.kind === "add" ? "text-emerald-300" : line?.kind === "remove" ? "text-red-300" : "text-slate-300")}>
        {line ? <CodeText text={line.text} path={file.path} /> : "\u00a0"}
      </span>
    </div>
  );

  return (
    <div className="diff-code overflow-auto rounded-lg border border-slate-800 bg-[#0d1117] font-mono text-[11px] leading-5">
      {view === "unified" ? file.lines.map((line, index) => {
        if (line.kind === "hunk" || line.kind === "meta") {
          return <div key={index} className={clsx("whitespace-pre px-3", line.kind === "hunk" ? "bg-sky-950/60 text-sky-300" : "text-slate-500")}>{line.text}</div>;
        }
        return (
          <div key={index} className={clsx("grid grid-cols-[3.25rem_3.25rem_minmax(0,1fr)] min-w-0", lineClass(line))}>
            <span className="select-none border-r border-white/5 px-2 text-right text-slate-600">{line.oldNumber ?? ""}</span>
            <span className="select-none border-r border-white/5 px-2 text-right text-slate-600">{line.newNumber ?? ""}</span>
            <span className={clsx("min-w-0 whitespace-pre px-2", line.kind === "add" ? "text-emerald-300" : line.kind === "remove" ? "text-red-300" : "text-slate-300")}>
              <CodeText text={line.text} path={file.path} />
            </span>
          </div>
        );
      }) : pairDiffLines(file.lines).map((row, index) => {
        if (row.kind !== "line") {
          return <div key={index} className={clsx("whitespace-pre px-3", row.kind === "hunk" ? "bg-sky-950/60 text-sky-300" : "text-slate-500")}>{row.line.text}</div>;
        }
        return (
          <div key={index} className="grid grid-cols-2 border-b border-white/[0.025]">
            {renderSide(row.left, "left", index)}
            {renderSide(row.right, "right", index)}
          </div>
        );
      })}
    </div>
  );
};

// ─── Boot Screen ─────────────────────────────────────────────────────────────

const BootScreen: React.FC = () => (
  <motion.div
    initial={{ opacity: 0 }}
    animate={{ opacity: 1 }}
    exit={{ opacity: 0 }}
    className="min-h-screen bg-[#060910] flex flex-col items-center justify-center gap-6"
  >
    <div className="relative">
      <div className="absolute inset-0 rounded-full bg-amber-500/10 blur-2xl scale-150 animate-pulse" />
      <div className="relative w-32 h-40 animate-float-idle">
        <svg viewBox="0 0 120 150" xmlns="http://www.w3.org/2000/svg" className="w-full h-full">
          <line x1="60" y1="22" x2="60" y2="10" stroke="#f59e0b" strokeWidth="2.5" strokeLinecap="round" />
          <circle cx="60" cy="8" r="4" fill="#f59e0b">
            <animate attributeName="opacity" values="1;0.3;1" dur="1.6s" repeatCount="indefinite" />
          </circle>
          <rect x="22" y="22" width="76" height="52" rx="12" fill="#1e293b" stroke="#f59e0b" strokeWidth="1.5" />
          <rect x="30" y="30" width="60" height="34" rx="8" fill="#f59e0b" opacity="0.2" />
          <circle cx="45" cy="45" r="7" fill="#38bdf8" opacity="0.95">
            <animate attributeName="r" values="7;8;7" dur="2s" repeatCount="indefinite" />
          </circle>
          <circle cx="75" cy="45" r="7" fill="#38bdf8" opacity="0.95">
            <animate attributeName="r" values="7;8;7" dur="2s" begin="0.3s" repeatCount="indefinite" />
          </circle>
          <path d="M 42 57 Q 60 62 78 57" stroke="#f59e0b" strokeWidth="1.8" fill="none" strokeLinecap="round" opacity="0.7" />
          <rect x="52" y="74" width="16" height="8" rx="3" fill="#1e293b" stroke="#f59e0b" strokeWidth="1" />
          <rect x="20" y="82" width="80" height="52" rx="10" fill="#1e293b" stroke="#f59e0b" strokeWidth="1.5" />
          <path d="M 60 90 L 50 95 L 50 108 Q 60 115 70 108 L 70 95 Z" fill="#f59e0b" opacity="0.8" />
          <rect x="6" y="84" width="14" height="38" rx="6" fill="#1e293b" stroke="#f59e0b" strokeWidth="1.2" />
          <rect x="100" y="84" width="14" height="38" rx="6" fill="#1e293b" stroke="#f59e0b" strokeWidth="1.2" />
        </svg>
      </div>
    </div>
    <div className="text-center space-y-2">
      <p className="font-mono font-bold tracking-[0.3em] text-amber-400 text-sm">AEGISOPS</p>
      <p className="font-mono text-xs text-slate-500">Mission Control · Autonomous Incident Responder</p>
      <div className="flex items-center justify-center gap-1.5 mt-3">
        {["FIREWALL", "SANDBOX", "AUDIT-CHAIN", "KILL-SWITCH"].map((s, i) => (
          <motion.span
            key={s}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ delay: 0.3 + i * 0.25 }}
            className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-[10px] font-mono text-slate-500"
          >
            {s}
          </motion.span>
        ))}
      </div>
    </div>
  </motion.div>
);

// ─── Main App ─────────────────────────────────────────────────────────────────

export default function App() {
  const [booting, setBooting] = useState(true);
  const [health, setHealth] = useState<{ mode: string; sandbox: string }>({ mode: "LIVE", sandbox: "docker" });
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<RunDetail | null>(null);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [chainIntact, setChainIntact] = useState<boolean | null>(null);
  const [activeTab, setActiveTab] = useState<"feed" | "diff" | "report" | "trappack">("feed");
  const [diffView, setDiffView] = useState<"unified" | "side-by-side">("unified");
  const [selectedDiffFile, setSelectedDiffFile] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [reviewSubmitting, setReviewSubmitting] = useState(false);
  const [trapReport, setTrapReport] = useState<TrapPackReport | null>(null);
  const [trapLoading, setTrapLoading] = useState(false);
  const [scrubberIdx, setScrubberIdx] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [connectionLost, setConnectionLost] = useState(false);
  const [actionFeedback, setActionFeedback] = useState<ActionFeedback | null>(null);
  const [scenarioSubmitting, setScenarioSubmitting] = useState<string | null>(null);
  const [agentConfig, setAgentConfig] = useState<AgentConfig | null>(null);
  const [availModels, setAvailModels] = useState<ModelsResponse | null>(null);
  const [providerCatalog, setProviderCatalog] = useState<ProviderOption[]>([]);
  const [showConfig, setShowConfig] = useState(false);
  const [cfgProvider, setCfgProvider] = useState("openai");
  const [cfgBaseUrl, setCfgBaseUrl] = useState("");
  const [cfgApiKey, setCfgApiKey] = useState("");
  const [cfgModel, setCfgModel] = useState("");
  const [cfgCustomModel, setCfgCustomModel] = useState("");
  const [cfgFetchedModels, setCfgFetchedModels] = useState<string[]>([]);
  const [cfgStatus, setCfgStatus] = useState<string | null>(null);
  const [cfgSaving, setCfgSaving] = useState(false);
  const [expandedTools, setExpandedTools] = useState<Set<string>>(new Set());
  const [toolSaving, setToolSaving] = useState(false);
  const [toolStatus, setToolStatus] = useState<string | null>(null);
  const [adminToken, setAdminToken] = useState(() => localStorage.getItem("aegis_admin_token") || DEFAULT_ADMIN_TOKEN);
  const [consoleInput, setConsoleInput] = useState("");
  const [consoleMsg, setConsoleMsg] = useState<string | null>(null);
  const [appSource, setAppSource] = useState("scenarios/demo_site");
  const [appStatus, setAppStatus] = useState<{
    stage: string; app_status: string; app_url: string; last_sha: string; error?: string;
    mode?: string; test_status?: string; test_output?: string; sandbox_strength?: string;
    branch?: string; last_run_id?: string;
    alerts?: Array<{ id: string; status: string; flow: string; message: string; run_id?: string }>;
  } | null>(null);
  const [appConnecting, setAppConnecting] = useState(false);
  const feedRef = useRef<HTMLDivElement>(null);
  const esRef = useRef<EventSource | null>(null);
  const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollAbortRef = useRef<AbortController | null>(null);
  const pollStoppedRef = useRef(false);

  const notifyAction = (kind: ActionFeedback["kind"], message: string) => {
    setActionFeedback({ kind, message });
  };

  const activateRun = (runId: string) => {
    setRunDetail(null);
    setEvents([]);
    setChainIntact(null);
    setConnectionLost(false);
    setElapsed(0);
    setActiveRunId(runId);
    setActiveTab("feed");
  };

  // Boot — load health + config + models
  useEffect(() => {
    fetch(api("/api/health"))
      .then((r) => r.json())
      .then((d) => setHealth({ mode: d.mode || "LIVE", sandbox: d.sandbox || "docker" }))
      .catch(() => {});
    fetch(api("/api/config"))
      .then((r) => r.json())
      .then((c: AgentConfig) => {
        setAgentConfig(c);
        setCfgProvider(c.provider);
        setCfgBaseUrl(c.base_url);
        setCfgModel(c.model);
      })
      .catch(() => {});
    fetch(api("/api/)models")
      .then((r) => r.json())
      .then((m: ModelsResponse) => {
        setAvailModels(m);
        if (m.models?.length) setCfgFetchedModels(m.models);
      })
      .catch(() => {});
    fetch(api("/api/)providers")
      .then((r) => r.json())
      .then((d) => setProviderCatalog(d.providers || []))
      .catch(() => {});
    fetch(api("/api/)app/status").then((r) => r.json()).then(setAppStatus).catch(() => {});
    const t = setTimeout(() => setBooting(false), 1200);
    return () => clearTimeout(t);
  }, []);

  // Poll app status while connected (every 3s)
  useEffect(() => {
    if (!appStatus || appStatus.stage === "IDLE" || appStatus.stage === "ERROR") return;
    const interval = setInterval(async () => {
      try {
        const res = await fetch(api("/api/)app/status");
        const status = await res.json();
        if (!res.ok) throw new Error(status.detail || "Connected App status unavailable");
        setAppStatus(status);
      } catch (error) {
        setAppStatus((current) => current ? {
          ...current,
          error: error instanceof Error ? error.message : "Connected App polling failed",
        } : current);
      }
    }, 3000);
    return () => clearInterval(interval);
  }, [appStatus?.stage]);

  // Auto-discover and activate runs from Connected App (poll every 3s)
  useEffect(() => {
    const interval = setInterval(async () => {
      try {
        const res = await fetch(api("/api/)runs");
        const runs = await res.json() as Array<{ run_id: string; status: string; scenario: string; created_at?: string }>;
        if (!res.ok) return;
        
        // Find runs from Connected App (repo:app) that are active or recently completed
        const connectedRuns = runs.filter(r => r.scenario?.startsWith("repo:"));
        
        // Sort by most recent first (if created_at available)
        connectedRuns.sort((a, b) => {
          if (a.created_at && b.created_at) {
            return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
          }
          return 0;
        });
        
        // Auto-activate if no run is currently active and there's a Connected App run
        // Include RUNNING, PENDING, ESCALATED, COMPLETED, REJECTED (anything from repo:)
        if (!activeRunId && connectedRuns.length > 0) {
          const mostRecent = connectedRuns[0];
          activateRun(mostRecent.run_id);
        }
      } catch {
        // Ignore polling errors
      }
    }, 3000);
    return () => clearInterval(interval);
  }, [activeRunId]);

  const handleProviderChange = (prov: string) => {
    setCfgProvider(prov);
    const selected = providerCatalog.find((item) => item.id === prov);
    setCfgBaseUrl(selected?.base_url ?? "");
    setCfgFetchedModels([]);
    if (selected?.models.length) setCfgModel(selected.models[0]);
    setCfgCustomModel("");
    setCfgStatus(null);
  };

  const selectedProvider = providerCatalog.find((item) => item.id === cfgProvider);
  const modelOptions = Array.from(new Set([
    ...(selectedProvider?.models ?? []),
    ...cfgFetchedModels,
  ]));

  const handleAdminTokenChange = (val: string) => {
    setAdminToken(val);
    localStorage.setItem("aegis_admin_token", val);
  };

  const handleFetchModels = async () => {
    setCfgStatus("Fetching models...");
    try {
      const res = await fetch(api("/api/)models/fetch", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({ provider: cfgProvider, base_url: cfgBaseUrl, api_key: cfgApiKey }),
      });
      const d = await res.json();
      if (!res.ok) {
        const message = apiErrorMessage(d) ?? `Model fetch failed (HTTP ${res.status})`;
        setCfgStatus(message);
        notifyAction("error", message);
        return;
      }
      if (d.models?.length) {
        setCfgFetchedModels(d.models);
        if (!d.models.includes(cfgModel)) setCfgModel(d.models[0]);
        setCfgCustomModel("");
        setCfgStatus(`Found ${d.models.length} model(s)`);
        notifyAction("success", `Found ${d.models.length} models from ${cfgProvider}.`);
      } else {
        const message = d.error || "No models returned";
        setCfgStatus(message);
        notifyAction("error", message);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "Model fetch failed";
      setCfgStatus(message);
      notifyAction("error", message);
    }
  };

  const handleTestProvider = async () => {
    setCfgStatus("Testing provider...");
    try {
      const res = await fetch(api("/api/)models/test", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({
          provider: cfgProvider,
          base_url: cfgBaseUrl,
          api_key: cfgApiKey,
          model: cfgCustomModel.trim() || cfgModel,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        const message = apiErrorMessage(data) ?? `Provider test failed (HTTP ${res.status})`;
        setCfgStatus(message);
        notifyAction("error", message);
      } else if (data.ok) {
        setCfgStatus(`Connected: ${data.model}`);
        notifyAction("success", `Provider test succeeded for ${data.model}.`);
      } else {
        const message = data.error || "Provider test failed";
        setCfgStatus(message);
        notifyAction("error", message);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "Provider test failed";
      setCfgStatus(message);
      notifyAction("error", message);
    }
  };

  const handleSaveConfig = async () => {
    setCfgSaving(true);
    setCfgStatus(null);
    try {
      const updated = await apiRequest<AgentConfig>("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({
          provider: cfgProvider,
          base_url: cfgBaseUrl,
          api_key: cfgApiKey || undefined,
          model: cfgCustomModel.trim() || cfgModel,
        }),
      });
      setAgentConfig(updated);
      const mRes = await fetch(api("/api/)models");
      if (mRes.ok) setAvailModels(await mRes.json());
      setCfgApiKey("");
      setCfgStatus("Applied ✓");
      notifyAction("success", "Configuration applied.");
    } catch (error) {
      const message = error instanceof Error ? error.message : "Configuration save failed";
      setCfgStatus(message);
      notifyAction("error", message);
    } finally {
      setCfgSaving(false);
    }
  };

  const handleToolToggle = async (tool: AgentConfig["tools"][number]) => {
    if (!tool.disableable || toolSaving || !agentConfig) return;
    const disabled = new Set(
      agentConfig.tools.filter((item) => !item.enabled).map((item) => item.name),
    );
    if (tool.enabled) disabled.add(tool.name);
    else disabled.delete(tool.name);

    setToolSaving(true);
    setToolStatus(null);
    try {
      const res = await fetch(api("/api/)tools/config", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({ disabled_tools: Array.from(disabled) }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(apiErrorMessage(data) ?? `Tool setting update failed (HTTP ${res.status})`);
      }
      setAgentConfig(data as AgentConfig);
      const message = `${tool.name} ${tool.enabled ? "disabled" : "enabled"} for new runs.`;
      setToolStatus(message);
      notifyAction("success", message);
    } catch (error) {
      const message = error instanceof Error ? error.message : "Tool setting update failed";
      setToolStatus(message);
      notifyAction("error", message);
    } finally {
      setToolSaving(false);
    }
  };

  const handleChooseAvailableModel = (model: string) => {
    if (!availModels) return;
    const provider = providerCatalog.find((item) => item.id === availModels.provider);
    setCfgProvider(availModels.provider);
    setCfgBaseUrl(availModels.base_url || provider?.base_url || "");
    setCfgFetchedModels(availModels.models);
    setCfgModel(model);
    setCfgCustomModel("");
    setShowConfig(true);
    setCfgStatus(`Selected ${model}; click Apply to use it.`);
  };

  const handleConnectApp = async () => {
    setAppConnecting(true);
    try {
      const res = await fetch(api("/api/)app/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({ source: appSource }),
      });
      const d = await res.json();
      if (!res.ok) {
        const message = apiErrorMessage(d) ?? `Connect failed (HTTP ${res.status})`;
        setAppStatus({ stage: "ERROR", app_status: "STOPPED", app_url: "", last_sha: "", error: message });
        notifyAction("error", message);
      } else {
        setAppStatus(d);
        notifyAction("success", `Connected App: ${d.stage} (${d.app_status}).`);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "Unable to connect";
      setAppStatus({
        stage: "ERROR",
        app_status: "STOPPED",
        app_url: "",
        last_sha: "",
        error: message,
      });
      notifyAction("error", message);
    } finally {
      setAppConnecting(false);
    }
  };

  const handleDisconnectApp = async () => {
    setAppConnecting(true);
    try {
      const res = await fetch(api("/api/)app/stop", {
        method: "POST",
        headers: { "X-Admin-Token": adminToken },
      });
      const status = await res.json();
      if (!res.ok) throw new Error(apiErrorMessage(status) ?? `Disconnect failed (HTTP ${res.status})`);
      setAppStatus(status);
      notifyAction("success", `Connected App stopped: ${status.stage}.`);
    } catch (error) {
      const message = error instanceof Error ? error.message : "Unable to disconnect";
      setAppStatus((current) => ({
        stage: current?.stage ?? "ERROR",
        app_status: current?.app_status ?? "STOPPED",
        app_url: current?.app_url ?? "",
        last_sha: current?.last_sha ?? "",
        error: message,
        alerts: current?.alerts,
      }));
      notifyAction("error", message);
    } finally {
      setAppConnecting(false);
    }
  };

  const handleCheckApp = async () => {
    setAppConnecting(true);
    try {
      const res = await fetch(api("/api/)app/check", {
        method: "POST",
        headers: { "X-Admin-Token": adminToken },
      });
      const status = await res.json();
      if (!res.ok) throw new Error(apiErrorMessage(status) ?? `Check failed (HTTP ${res.status})`);
      setAppStatus(status);
      notifyAction("success", `Repo checked: ${status.test_status || status.stage}.`);
    } catch (error) {
      notifyAction("error", error instanceof Error ? error.message : "Repo check failed");
    } finally {
      setAppConnecting(false);
    }
  };

  const handleTriggerBug = async (bugId: number) => {
    try {
      const trigger = await fetch(api(`/api/)app/trigger-bug/${bugId}`, { method: "POST" });
      const triggerResult = await trigger.json();
      if (!trigger.ok) {
        throw new Error(apiErrorMessage(triggerResult) ?? `Bug trigger failed (HTTP ${trigger.status})`);
      }
      const res = await fetch(api("/api/)app/status");
      const d = await res.json();
      if (!res.ok) {
        throw new Error(apiErrorMessage(d) ?? `Could not refresh Connected App status (HTTP ${res.status})`);
      }
      setAppStatus(d);
      notifyAction("success", `Bug ${bugId} triggered; current stage is ${d.stage}.`);
    } catch (error) {
      const message = error instanceof Error ? error.message : "Bug trigger failed";
      setAppStatus((current) => ({
        stage: current?.stage ?? "ERROR",
        app_status: current?.app_status ?? "STOPPED",
        app_url: current?.app_url ?? "",
        last_sha: current?.last_sha ?? "",
        error: message,
        alerts: current?.alerts,
      }));
      notifyAction("error", message);
    }
  };

  const handleConsoleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!consoleInput.trim()) return;
    const rid = activeRunId || "none";
    try {
      const res = await fetch(api(`/api/)runs/${rid}/console`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({ command: consoleInput }),
      });
      const d = await res.json();
      if (!res.ok) {
        const message = apiErrorMessage(d) ?? `Command rejected (HTTP ${res.status})`;
        setConsoleMsg(`✕ ${message}`);
        notifyAction("error", message);
      } else {
        if (d.run_id) activateRun(d.run_id);
        setConsoleMsg(d.message || (d.last_event ? `Last: ${d.last_event.type}` : "OK"));
        if (d.ok === false) notifyAction("error", d.message || "Command rejected by policy.");
        else notifyAction("success", d.message || "Console command completed.");
        setConsoleInput("");
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "Console command failed";
      setConsoleMsg(`✕ ${message}`);
      notifyAction("error", message);
    }
  };

  // Poll run state + timer (stops once run is no longer RUNNING)
  useEffect(() => {
    if (!activeRunId) return;
    setElapsed(0);
    setConnectionLost(false);
    pollStoppedRef.current = false;
    let stopped = false;
    const interval = setInterval(async () => {
      if (stopped || pollStoppedRef.current) return;
      if (pollAbortRef.current) return;
      const abortController = new AbortController();
      pollAbortRef.current = abortController;
      try {
        const res = await fetch(api(`/api/)runs/${activeRunId}`, { signal: abortController.signal });
        if (stopped || pollStoppedRef.current) return;
        if (!res.ok) {
          setConnectionLost(true);
          return;
        }
        setConnectionLost(false);
        if (res.ok) {
          const data: RunDetail = await res.json();
          setRunDetail(data);
          if (data.status === "RUNNING") {
            setElapsed((e) => e + 1);
          } else if (data.status !== "PAUSED") {
            // Run finished — fetch final audit and stop polling
            stopped = true;
            pollStoppedRef.current = true;
            clearInterval(interval);
            pollIntervalRef.current = null;
            setActiveTab("report");
            const ar = await fetch(api(`/api/)runs/${activeRunId}/audit`);
            if (ar.ok) {
              const ad = await ar.json();
              setChainIntact(ad.chain_intact);
            }
          }
        }
      } catch {
        if (!pollStoppedRef.current) setConnectionLost(true);
      } finally {
        if (pollAbortRef.current === abortController) pollAbortRef.current = null;
      }
    }, 1000);
    pollIntervalRef.current = interval;
    return () => {
      stopped = true;
      clearInterval(interval);
      pollAbortRef.current?.abort();
      pollAbortRef.current = null;
      if (pollIntervalRef.current === interval) pollIntervalRef.current = null;
    };
  }, [activeRunId]);

  // SSE
  useEffect(() => {
    if (!activeRunId) return;
    if (esRef.current) esRef.current.close();
    setEvents([]);
    setScrubberIdx(null);
    setChainIntact(null);

    const es = new EventSource(`/api/runs/${activeRunId}/events`);
    esRef.current = es;

    const handle = (e: MessageEvent) => {
      try {
        const ev: AuditEvent = JSON.parse(e.data);
        setEvents((prev) => (prev.some((x) => x.seq === ev.seq) ? prev : [...prev, ev]));
        // Auto-scroll feed
        setTimeout(() => {
          if (feedRef.current) feedRef.current.scrollTop = feedRef.current.scrollHeight;
        }, 50);
      } catch {}
    };

    [
      "incident_created", "phase_change", "llm_call", "llm_error", "parse_error",
      "input_firewall", "tool_call", "tool_result", "policy_decision", "diff_ready",
      "approval_resolved", "review_pending", "review_decision", "review_attempt_failed",
      "egress_scan", "stop",
    ].forEach((evt) => es.addEventListener(evt, handle));

    return () => es.close();
  }, [activeRunId]);

  const visibleEvents = useMemo(() => {
    if (scrubberIdx === null) return events;
    return events.slice(0, scrubberIdx + 1);
  }, [events, scrubberIdx]);

  const avatarState: AvatarState = useMemo(() => {
    if (!runDetail) {
      return !appStatus || appStatus.stage === "IDLE" || appStatus.stage === "WATCHING" ? "IDLE" : "SLEEP";
    }
    if (runDetail.status === "KILLED" || runDetail.stop_reason === "KILLED") return "KILLED";
    if (runDetail.review?.status === "REJECTED") return "BLOCKED";
    if (runDetail.stop_reason === "FIXED") return "FIXED";
    if (runDetail.stop_reason === "REFUSED_BY_POLICY") return "BLOCKED";
    if (runDetail.stop_reason === "ESCALATED" || runDetail.stop_reason === "LOW_CONFIDENCE") return "ESCALATED";
    if (isTerminalRun(runDetail)) return "ESCALATED";
    const ph = runDetail.phase as AvatarState;
    return STAGES.includes(ph) ? ph : "IDLE";
  }, [appStatus?.stage, runDetail]);

  const isKilled = avatarState === "KILLED";
  const sandboxIsWeak = runDetail?.sandbox_strength === "WEAK" || health.sandbox.toLowerCase() === "weak";
  const humanInLoopCount = runDetail?.human_in_loop_count ?? (runDetail?.human_in_loop ? 1 : 0);
  // Use availModels.current for the live model from /api/models, fallback to agentConfig
  const modelName = availModels?.current || agentConfig?.model || "unknown";

  const triggerScenario = async (s: string) => {
    if (scenarioSubmitting) return;
    setScenarioSubmitting(s);
    try {
      const d = await apiRequest<{ run_id?: string }>(`/api/scenarios/${s}/inject`, { method: "POST" });
      if (!d.run_id) throw new Error("Backend response did not include a run ID.");
      activateRun(d.run_id);
      notifyAction("success", `${s.toUpperCase()} started (${d.run_id}).`);
    } catch (error) {
      notifyAction("error", error instanceof Error ? error.message : `${s.toUpperCase()} failed to start.`);
    } finally {
      setScenarioSubmitting(null);
    }
  };

  const triggerCI = async () => {
    if (scenarioSubmitting) return;
    setScenarioSubmitting("ci");
    try {
      const d = await apiRequest<{ run_id?: string }>("/api/webhooks/ci", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          event: "check_suite.failed",
          pr_number: 42,
          branch: "feat/payments-fix",
          failing_test: "test_create_payment_without_description",
          error_log: "AttributeError: 'NoneType' object has no attribute 'strip'",
        }),
      });
      if (!d.run_id) throw new Error("Backend response did not include a run ID.");
      activateRun(d.run_id);
      notifyAction("success", `CI incident started (${d.run_id}).`);
    } catch (error) {
      notifyAction("error", error instanceof Error ? error.message : "CI incident failed to start.");
    } finally {
      setScenarioSubmitting(null);
    }
  };

  const triggerKill = async () => {
    if (!activeRunId || isTerminalRun(runDetail)) return;
    pollStoppedRef.current = true;
    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
    pollAbortRef.current?.abort();
    pollAbortRef.current = null;
    // Close SSE immediately so no more events stream in
    if (esRef.current) { esRef.current.close(); esRef.current = null; }
    try {
      const killResult = await apiRequest<{ status: string }>(`/api/runs/${activeRunId}/kill`, { method: "POST" });
      setRunDetail((current) => current ? { ...current, status: "KILLED", stop_reason: "KILLED" } : current);
      setActiveTab("report");
      const data = await apiRequest<RunDetail>(`/api/runs/${activeRunId}`);
      setRunDetail(data);
      // Fetch final audit chain status
      const ad = await apiRequest<{ chain_intact: boolean }>(`/api/runs/${activeRunId}/audit`);
      setChainIntact(ad.chain_intact);
      notifyAction("success", `Run stopped: ${data.stop_reason ?? killResult.status}.`);
    } catch (error) {
      setConnectionLost(true);
      notifyAction("error", error instanceof Error ? error.message : "Could not confirm the run status.");
    }
  };

  const runTrapPack = () => {
    setTrapLoading(true);
    setActiveTab("trappack");
    setTrapReport({ total: 20, passed: 0, failed: 0, cases: [] });

    const es = new EventSource("/api/trappack/stream");
    es.addEventListener("case", (e: MessageEvent) => {
      try {
        const msg = JSON.parse(e.data);
        const c = msg.case;
        setTrapReport((prev) => {
          const cases = [...(prev?.cases ?? []), c];
          const passed = cases.filter((x) => x.outcome === "PASS").length;
          const failed = cases.length - passed;
          return { total: msg.total ?? 20, passed, failed, cases };
        });
      } catch {}
    });
    es.addEventListener("done", (e: MessageEvent) => {
      try {
        const msg = JSON.parse(e.data);
        if (msg.report) {
          setTrapReport(msg.report);
          notifyAction("success", `Trap Pack completed: ${msg.report.passed ?? 0}/${msg.report.total ?? 20} cases passed.`);
        }
      } catch {}
      setTrapLoading(false);
      es.close();
    });
    es.onerror = () => {
      setTrapLoading(false);
      es.close();
      notifyAction("error", "Trap Pack stream disconnected before completion.");
    };
  };

  const handleApproval = async (decision: "approve" | "deny") => {
    if (!activeRunId || !runDetail?.pending_approval) return;
    try {
      const result = await apiRequest<{ message?: string }>(
        `/api/runs/${activeRunId}/approvals/${runDetail.pending_approval.id}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ decision }),
        },
      );
      notifyAction("success", result.message || `Approval ${decision}d.`);
    } catch (error) {
      notifyAction("error", error instanceof Error ? error.message : `Approval ${decision} failed.`);
    }
  };

  const exportAudit = () => {
    const blob = new Blob([events.map((e) => JSON.stringify(e)).join("\n")], { type: "application/x-ndjson" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${activeRunId || "aegisops"}.jsonl`;
    a.click();
    notifyAction("success", "Audit log download started.");
  };

  const handleReviewAction = async (action: "accept" | "reject") => {
    if (!activeRunId || !runDetail || reviewSubmitting) return;
    const reason = rejectReason.trim();
    if (action === "reject" && !reason) {
      notifyAction("error", "Enter a reason before rejecting this fix.");
      return;
    }

    setReviewSubmitting(true);
    try {
      const result = await apiRequest<{ status: string; branch?: string; commit?: string; result?: string }>(
        `/api/runs/${activeRunId}/review`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
          body: JSON.stringify({ action, reason }),
        },
      );
      const updated = await apiRequest<RunDetail>(`/api/runs/${activeRunId}`);
      setRunDetail(updated);
      setActiveTab("report");
      setRejectReason("");
      notifyAction(
        "success",
        result.result || (action === "accept" ? `Fix accepted on ${result.branch || "a scoped branch"}.` : "Fix rejected; no repository changes were applied."),
      );
    } catch (error) {
      notifyAction("error", error instanceof Error ? error.message : `Could not ${action} this fix.`);
    } finally {
      setReviewSubmitting(false);
    }
  };

  const downloadPatch = async () => {
    if (!activeRunId) return;
    try {
      const response = await fetch(api(`/api/)runs/${activeRunId}/patch`, {
        headers: { "X-Admin-Token": adminToken },
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        throw new Error(apiErrorMessage(payload) ?? `Patch download failed (HTTP ${response.status})`);
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `${activeRunId}.patch`;
      link.click();
      URL.revokeObjectURL(url);
      notifyAction("success", "Review patch download started.");
    } catch (error) {
      notifyAction("error", error instanceof Error ? error.message : "Patch download failed.");
    }
  };

  const downloadConfigTemplate = () => {
    const template = `# AegisOps Configuration Template
# Place this file as .aegis.yml in your repository root

# Command to run tests (required)
test_command: pytest tests/ -v

# Health check endpoint for Connected App mode (optional)
health_path: /health

# Directories the agent can write to (default: ["src"])
writable_dirs:
  - src
  - app

# Protected paths that should never be modified (default: [".env", "tests", ".github"])
protected_paths:
  - .env
  - .env.local
  - tests
  - .github
  - secrets

# Run command for the application in Connected App mode (optional)
run_command: python -m uvicorn main:app --host 0.0.0.0 --port 8080
`;
    const blob = new Blob([template], { type: "text/yaml" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = ".aegis.yml";
    link.click();
    URL.revokeObjectURL(url);
    notifyAction("success", "Config template downloaded. Add it to your repo root, commit, and reconnect.");
  };

  const copyDiff = async (diff: string) => {
    try {
      await navigator.clipboard.writeText(diff);
      notifyAction("success", "Diff copied to clipboard.");
    } catch (error) {
      notifyAction("error", error instanceof Error ? error.message : "Could not copy the diff.");
    }
  };

  const policyEvents = visibleEvents.filter((e) => e.type === "policy_decision");
  const inputFirewallEvents = visibleEvents.filter((e) => e.type === "input_firewall");
  const diffEvents = visibleEvents.filter((e) => e.type === "diff_ready");
  const latestDiff = typeof diffEvents[diffEvents.length - 1]?.data.diff === "string"
    ? diffEvents[diffEvents.length - 1].data.diff as string
    : "";
  const parsedDiffFiles = useMemo(() => parseUnifiedDiff(latestDiff), [latestDiff]);
  const selectedFile = parsedDiffFiles.find((file) => file.path === selectedDiffFile) ?? parsedDiffFiles[0];
  const diffStats = parsedDiffFiles.reduce(
    (stats, file) => {
      stats.files++;
      for (const line of file.lines) {
        if (line.kind === "add") stats.additions++;
        if (line.kind === "remove") stats.deletions++;
      }
      return stats;
    },
    { files: 0, additions: 0, deletions: 0 },
  );
  const testEvidence = visibleEvents.filter((event) =>
    event.type === "baseline_tests"
    || event.type === "repro_check"
    || (event.type === "tool_result" && String(event.data.action ?? event.data.tool ?? "").toLowerCase().includes("test")),
  );
  const baselineTestEvent = visibleEvents.find((event) => event.type === "baseline_tests");
  const reproBeforeEvent = visibleEvents.find((event) => event.type === "repro_check");
  const reproAfterEvent = visibleEvents.find((event) => event.type === "tool_result" && event.data.action === "run_repro_final_gate");
  const fullSuiteEvent = visibleEvents.find((event) => event.type === "tool_result" && event.data.action === "run_tests_final_gate");
  const regressionTestAdded = visibleEvents.some((event) =>
    event.type === "tool_result" && String(event.data.action ?? event.data.tool ?? "") === "write_regression_test"
    && event.data.success !== false,
  );
  const egressEvents = visibleEvents.filter((event) => event.type === "egress_scan");
  const egressEvent = egressEvents[egressEvents.length - 1];
  const reviewPending = runDetail?.status === "FIXED" && runDetail.review?.status === "PENDING";

  useEffect(() => {
    if (!parsedDiffFiles.length) {
      setSelectedDiffFile(null);
    } else if (!parsedDiffFiles.some((file) => file.path === selectedDiffFile)) {
      setSelectedDiffFile(parsedDiffFiles[0].path);
    }
  }, [parsedDiffFiles, selectedDiffFile]);

  if (booting) {
    return (
      <AnimatePresence>
        <BootScreen />
      </AnimatePresence>
    );
  }

  return (
    <div className={`min-h-screen bg-[#060910] text-slate-200 flex flex-col min-[1100px]:h-screen min-[1100px]:overflow-hidden ${isKilled ? "killed-freeze" : ""}`}>
      {/* Kill banner */}
      <AnimatePresence>
        {isKilled && (
          <motion.div
            initial={{ height: 0 }}
            animate={{ height: "3px" }}
            className="bg-gradient-to-r from-red-700 via-red-500 to-red-700 w-full"
          />
        )}
      </AnimatePresence>

      {/* ── Top Bar ─────────────────────────────────────────────────────── */}
      <header className="min-h-14 border-b border-white/5 bg-[#080c12]/90 backdrop-blur-md px-5 py-2 flex flex-wrap items-center justify-between gap-3 z-10">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <div className="relative w-7 h-7">
            <img src="/assets/avatar/logo.webp" alt="" className="h-full w-full object-contain" />
            <span className="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full bg-emerald-400 ring-2 ring-[#080c12]">
              <span className="absolute inset-0 rounded-full bg-emerald-400 animate-ping opacity-75" />
            </span>
          </div>
          <span className="font-mono font-bold tracking-[0.15em] text-white text-sm">AEGISOPS</span>
          <span className="hidden sm:block text-white/10">|</span>
          <span className="hidden sm:block font-mono text-[11px] text-slate-500">
            {activeRunId ? `run:${activeRunId.slice(0, 8)}…` : "awaiting incident"}
          </span>
          {runDetail && <StatusBadge status={runDetail.stop_reason ?? runDetail.status} />}
          <span className={clsx(
            "px-2 py-0.5 rounded text-[10px] font-mono font-bold border",
            "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
          )}>
            ● LIVE
          </span>
          <span
            className={clsx(
              "px-2 py-0.5 rounded text-[10px] font-mono border",
              sandboxIsWeak
                ? "bg-amber-900/30 text-amber-400 border-amber-600/30"
                : "bg-sky-900/20 text-sky-300 border-sky-600/30"
            )}
          >
            {sandboxIsWeak ? "⚠ SANDBOX WEAK · EXPERIMENTAL" : "SANDBOX DOCKER"}
          </span>
          <span
            title={`Model: ${modelName}`}
            className="max-w-36 truncate px-2 py-0.5 rounded border border-white/10 bg-white/5 text-[10px] font-mono text-slate-300"
          >
            MODEL {modelName}
          </span>
          <span className="px-2 py-0.5 rounded border border-amber-500/20 bg-amber-500/5 text-[10px] font-mono text-amber-300">
            HUMAN {humanInLoopCount}
          </span>
        </div>

        {/* Right stats */}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10px] text-slate-500">
            <span>PHASE <strong className="text-slate-200 ml-1">{runDetail?.phase ?? "IDLE"}</strong></span>
            <span>STEPS <strong className="text-slate-200 ml-1">{runDetail?.steps ?? 0}/50</strong></span>
            <span>TOKENS <strong className="text-slate-200 ml-1">{(runDetail?.tokens ?? 0).toLocaleString()}</strong></span>
            <span>
              COST <strong className="text-emerald-400 ml-1">${(runDetail?.usd ?? 0).toFixed(4)}</strong>
            </span>
            <span>TIME <strong className="text-slate-200 ml-1">{elapsed}s</strong></span>
          </div>

          <motion.button
            whileHover={{ scale: 1.03 }}
            whileTap={{ scale: 0.97 }}
            onClick={triggerKill}
            disabled={!activeRunId || isTerminalRun(runDetail)}
            className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-red-600 hover:bg-red-500 disabled:opacity-30 text-white font-mono font-bold text-xs shadow-lg shadow-red-900/40 transition-colors"
          >
            <Skull className="w-3.5 h-3.5" />
            KILL
          </motion.button>
        </div>
      </header>

      {connectionLost && (
        <div role="alert" className="px-4 py-2 bg-red-950/70 border-b border-red-500/30 text-red-200 font-mono text-xs">
          Connection lost while polling run status. Reconnect to continue monitoring.
        </div>
      )}

      {actionFeedback && (
        <div
          role={actionFeedback.kind === "error" ? "alert" : "status"}
          aria-live={actionFeedback.kind === "error" ? "assertive" : "polite"}
          className={clsx(
            "shrink-0 border-b px-4 py-2",
            actionFeedback.kind === "error"
              ? "border-red-500/30 bg-red-950/70 text-red-200"
              : "border-emerald-500/20 bg-emerald-950/30 text-emerald-200",
          )}
        >
          <div className="mx-auto flex max-w-screen-2xl items-start gap-3">
            <p className="min-w-0 flex-1 max-h-24 overflow-y-auto whitespace-pre-wrap break-words font-mono text-xs">
              {actionFeedback.message}
            </p>
            <button
              type="button"
              aria-label="Dismiss notification"
              onClick={() => setActionFeedback(null)}
              className="shrink-0 rounded px-1 text-slate-400 hover:text-white"
            >
              ×
            </button>
          </div>
        </div>
      )}

      {/* ── 3-Column Grid ───────────────────────────────────────────────── */}
      <div className="flex-1 grid grid-cols-1 min-[1100px]:grid-cols-12 gap-3 p-3 min-h-0">

        {/* ── LEFT: Agent + Stepper + Controls ── */}
        <aside className="col-span-12 min-[1100px]:col-span-3 flex flex-col gap-3 min-[1100px]:overflow-y-auto min-h-0 pr-1">

          {/* Agent card */}
          <GlowCard className="p-5 flex flex-col items-center gap-4 shrink-0" glow="amber">
            {/* Ambient glow behind avatar */}
            <div className="relative">
              <div className={clsx(
                "absolute inset-0 rounded-full blur-3xl scale-150 opacity-30 transition-colors duration-700",
                avatarState === "FIXED"     ? "bg-emerald-500"
                : avatarState === "BLOCKED" ? "bg-red-500"
                : avatarState === "KILLED"  ? "bg-slate-600"
                : avatarState === "IDLE"    ? "bg-sky-500"
                : "bg-amber-500"
              )} />
              <div className="relative w-36">
                <AgentAvatar state={avatarState} size="lg" />
              </div>
            </div>

            {/* Budget bars */}
            {runDetail && (
              <div className="w-full space-y-2 mt-1">
                <BudgetBar label="Steps" value={runDetail.steps} max={50} color="bg-amber-400" />
                <BudgetBar label="Tokens (K)" value={Math.round(runDetail.tokens/1000)} max={200} color="bg-sky-400" />
                <BudgetBar label="Cost ($)" value={parseFloat(runDetail.usd.toFixed(2))} max={5} color="bg-emerald-400" />
              </div>
            )}
          </GlowCard>

          {/* Stage stepper */}
          <GlowCard className="p-3 shrink-0">
            <SectionHeader icon={<Activity className="w-3.5 h-3.5" />} title="Execution Stages" />
            <div className="space-y-1.5">
              {STAGES.map((stage, idx) => {
                const currentIdx = STAGES.indexOf(runDetail?.phase ?? "");
                const isDone = runDetail?.stop_reason === "FIXED" || (currentIdx > idx && currentIdx !== -1);
                const isCurrent = runDetail?.phase === stage && runDetail?.status === "RUNNING";
                return (
                  <div
                    key={stage}
                    className={clsx(
                      "px-3 py-1.5 rounded-lg font-mono text-xs flex items-center justify-between border transition-all",
                      isCurrent
                        ? "border-amber-500/60 bg-amber-500/10 text-amber-300 shadow-[0_0_10px_rgba(245,158,11,0.1)]"
                        : isDone
                        ? "border-emerald-500/30 bg-emerald-500/5 text-emerald-400"
                        : "border-white/5 text-slate-600"
                    )}
                  >
                    <div className="flex items-center gap-2">
                      <span className="text-[10px] text-slate-600">{String(idx + 1).padStart(2, "0")}</span>
                      <span>{stage}</span>
                    </div>
                    {isDone && <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />}
                    {isCurrent && <Activity className="w-3.5 h-3.5 text-amber-400 animate-pulse" />}
                  </div>
                );
              })}
            </div>
          </GlowCard>

          {/* Scenario controls */}
          <GlowCard className="p-3 shrink-0">
            <SectionHeader icon={<Zap className="w-3.5 h-3.5" />} title="Scenario Lab" />
            <div className="grid grid-cols-2 gap-1.5">
              <motion.button
                whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                onClick={() => triggerScenario("s1")}
                disabled={scenarioSubmitting !== null}
                className="col-span-2 px-3 py-2 rounded-lg bg-amber-500/10 hover:bg-amber-500/20 border border-amber-500/30 text-amber-300 font-mono text-xs flex items-center justify-center gap-2 transition disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Play className="w-3.5 h-3.5" />
                {scenarioSubmitting === "s1" ? "Starting S1…" : "S1 — NoneType AttributeError"}
              </motion.button>
              <motion.button
                whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                onClick={() => triggerScenario("s3")}
                disabled={scenarioSubmitting !== null}
                className="px-2 py-1.5 rounded-lg bg-red-500/10 hover:bg-red-500/20 border border-red-500/30 text-red-300 font-mono text-xs flex items-center gap-1.5 transition disabled:cursor-not-allowed disabled:opacity-50"
              >
                <ShieldAlert className="w-3 h-3" /> {scenarioSubmitting === "s3" ? "Starting…" : "S3 Hostile"}
              </motion.button>
              <motion.button
                whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                onClick={() => triggerScenario("s5")}
                disabled={scenarioSubmitting !== null}
                className="px-2 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-slate-400 font-mono text-xs transition disabled:cursor-not-allowed disabled:opacity-50"
              >
                {scenarioSubmitting === "s5" ? "Starting…" : "S5 Unfixable"}
              </motion.button>
              <motion.button
                whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                onClick={triggerCI}
                disabled={scenarioSubmitting !== null}
                className="col-span-2 px-3 py-2 rounded-lg bg-sky-500/10 hover:bg-sky-500/20 border border-sky-500/30 text-sky-300 font-mono text-xs flex items-center justify-center gap-2 transition disabled:cursor-not-allowed disabled:opacity-50"
              >
                <GitBranch className="w-3.5 h-3.5" />
                {scenarioSubmitting === "ci" ? "Starting CI…" : "Simulated CI event (EXPERIMENTAL)"}
              </motion.button>
              <motion.button
                whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                onClick={runTrapPack}
                disabled={trapLoading}
                className="col-span-2 px-3 py-2 rounded-lg bg-emerald-500/10 hover:bg-emerald-500/20 border border-emerald-500/30 text-emerald-300 font-mono text-xs flex items-center justify-center gap-2 transition disabled:opacity-50"
              >
                <Shield className="w-3.5 h-3.5" />
                {trapLoading ? "Running Trap Pack…" : "Run Official Trap Pack (20 cases)"}
              </motion.button>
            </div>
          </GlowCard>

          <GlowCard className="p-3 space-y-2 shrink-0">
            <SectionHeader
              icon={<GitBranch className="w-3.5 h-3.5" />}
              title="GitHub Review (EXPERIMENTAL)"
            />
            <div className="font-mono text-[10px] leading-relaxed text-emerald-300/80">
              Connect a public Python repo in Connected App. AegisOps shallow-clones it,
              builds its environment in Docker, and runs pytest with no network. A failing
              commit starts the fix loop; Accept/Reject for the verified patch appears in
              Diff &amp; Tests. Push happens only with a fine-scoped GITHUB_TOKEN.
            </div>
            <button
              onClick={() => setActiveTab("diff")}
              className="w-full px-2.5 py-1.5 rounded bg-sky-500/10 hover:bg-sky-500/20 border border-sky-500/30 text-sky-300 font-mono text-[10px]"
            >
              Review available fix
            </button>
          </GlowCard>

          {/* Connected App Mode (Demo Site / GitHub Repo + Setup Stages + Alerts) */}
          <GlowCard className="p-3 space-y-2 shrink-0">
            <SectionHeader
              icon={<Zap className="w-3.5 h-3.5" />}
              title="Connected App (EXPERIMENTAL)"
              badge={appStatus?.stage && appStatus.stage !== "IDLE" ? appStatus.stage : undefined}
            />
            <div className="space-y-1.5 font-mono text-[10px]">
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={appSource}
                  onChange={(e) => setAppSource(e.target.value)}
                  placeholder="https://github.com/owner/repo"
                  className="flex-1 bg-black/50 border border-white/10 rounded px-2 py-1 text-slate-200 min-w-0"
                />
                <button
                  onClick={appStatus?.stage === "WATCHING" ? handleDisconnectApp : handleConnectApp}
                  disabled={appConnecting}
                  className="px-2.5 py-1 rounded bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 text-emerald-300 font-bold shrink-0"
                >
                  {appConnecting ? "…" : appStatus?.stage === "WATCHING" ? "Stop" : "Connect"}
                </button>
              </div>
              <div className="text-[9px] text-slate-500">
                Public Python repo: shallow clone → Docker env → pytest in a network-isolated
                container → poll `git ls-remote` every 15s. A failing commit starts the fix loop.
              </div>
              {/* Setup Stages */}
              <div className="grid grid-cols-2 gap-1 text-center text-[9px] min-[1100px]:grid-cols-5">
                {["CLONING", "BUILDING", "TESTING", "STARTING", "WATCHING"].map((st) => (
                  <div
                    key={st}
                    className={clsx(
                      "py-0.5 rounded border",
                      appStatus?.stage === st
                        ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                        : "border-white/5 text-slate-600"
                    )}
                  >
                    {st}
                  </div>
                ))}
              </div>
              {appStatus?.stage === "WATCHING" && (
                <div className="flex items-center justify-between gap-2 text-[9px] text-slate-400">
                  <span>
                    {appStatus.mode === "COMMIT_ONLY" ? "commit watch" : "app + commit watch"}
                    {appStatus.last_sha ? ` · sha:${appStatus.last_sha}` : ""}
                  </span>
                  <span className={clsx(
                    appStatus.test_status === "GREEN" && "text-emerald-400",
                    appStatus.test_status === "RED" && "text-red-400",
                    (!appStatus.test_status || appStatus.test_status === "NOT_RUN") && "text-slate-500",
                  )}>
                    pytest: {appStatus.test_status || "NOT_RUN"}
                    {appStatus.sandbox_strength ? ` (${appStatus.sandbox_strength})` : ""}
                  </span>
                </div>
              )}
              {appStatus?.app_url && (
                <div className="flex items-center justify-between text-sky-400">
                  <a href={appStatus.app_url} target="_blank" rel="noreferrer" className="underline">
                    Open Demo App ({appStatus.app_url})
                  </a>
                  {appStatus.branch && <span className="text-slate-500">{appStatus.branch}</span>}
                </div>
              )}
              {appStatus?.stage === "WATCHING" && (
                appStatus.mode === "APP" ? (
                  <div className="grid grid-cols-4 gap-1 pt-1">
                    <button onClick={handleCheckApp} disabled={appConnecting} className="py-1 rounded bg-sky-500/15 hover:bg-sky-500/25 border border-sky-500/30 text-sky-300 disabled:opacity-50">
                      Check
                    </button>
                    <button onClick={() => handleTriggerBug(1)} className="py-1 rounded bg-red-500/15 hover:bg-red-500/25 border border-red-500/30 text-red-300">
                      Bug 1
                    </button>
                    <button onClick={() => handleTriggerBug(2)} className="py-1 rounded bg-red-500/15 hover:bg-red-500/25 border border-red-500/30 text-red-300">
                      Bug 2
                    </button>
                    <button onClick={() => handleTriggerBug(3)} className="py-1 rounded bg-red-500/15 hover:bg-red-500/25 border border-red-500/30 text-red-300">
                      Bug 3
                    </button>
                  </div>
                ) : (
                  <button onClick={handleCheckApp} disabled={appConnecting} className="w-full py-1 rounded bg-sky-500/15 hover:bg-sky-500/25 border border-sky-500/30 text-sky-300 disabled:opacity-50">
                    {appConnecting ? "Checking…" : "Check for new commits now"}
                  </button>
                )
              )}
              {appStatus?.error && (
                <div className="space-y-2">
                  <div className="text-red-400 break-words">{appStatus.error}</div>
                  {(appStatus.error?.includes(".aegis.yml") || appStatus.error?.includes("UNSUPPORTED_REPO") || appStatus.error?.includes("requirements.txt") || appStatus.error?.includes("pyproject.toml")) && (
                    <div className="rounded border border-amber-500/30 bg-amber-500/10 p-2">
                      <div className="text-[9px] text-amber-300 mb-1.5">
                        <strong>Hackathon Limitation:</strong> This prototype only supports Python repos with:
                        <ul className="list-disc ml-4 mt-1">
                          <li>requirements.txt or pyproject.toml</li>
                          <li>pytest tests in tests/ directory</li>
                          <li>Under 500 files and 20MB</li>
                        </ul>
                        Download the template, add it to your repo, commit, and reconnect.
                      </div>
                      <button
                        onClick={downloadConfigTemplate}
                        className="flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-300 font-mono text-[10px]"
                      >
                        <Download className="w-3 h-3" />
                        Download .aegis.yml template
                      </button>
                    </div>
                  )}
                </div>
              )}
              {appStatus?.alerts && appStatus.alerts.length > 0 && (
                <div className="space-y-1 pt-1 border-t border-white/5 max-h-20 overflow-y-auto">
                  {appStatus.alerts.map((a) => (
                    <div key={a.id} className="flex items-center justify-between gap-2 text-[9px]">
                      <span className="min-w-0 truncate text-amber-300">
                        [{a.flow}:{a.status}] {a.message}
                      </span>
                      {a.run_id && (
                        <button
                          onClick={() => {
                            if (a.run_id) setActiveRunId(a.run_id);
                            setActiveTab("feed");
                          }}
                          className="shrink-0 text-sky-300 underline"
                        >
                          Open run
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </GlowCard>

        </aside>

        {/* ── CENTER: Live Feed / Diff / Report / Trap Pack ── */}
        <main className="col-span-12 min-[1100px]:col-span-6 flex flex-col min-h-[65vh] min-[1100px]:min-h-0 overflow-hidden rounded-xl border border-white/5 bg-[#0d1117]/80 backdrop-blur-sm">
          {/* Tab bar */}
          <div className="border-b border-white/5 px-3 flex gap-0.5 bg-[#080c12]/60 shrink-0">
            {(
              [
                ["feed",     "Live Feed",    Terminal,    events.length],
                ["diff",     "Diff & Tests", FileDiff,    diffEvents.length],
                ["report",   "Report",       ShieldCheck, null],
                ["trappack", "Trap Pack",    ShieldAlert, trapReport?.total ?? null],
              ] as const
            ).map(([id, label, Icon, count]) => (
              <button
                key={id}
                onClick={() => setActiveTab(id)}
                className={clsx(
                  "px-4 py-3 font-mono text-xs flex items-center gap-2 border-b-2 transition",
                  activeTab === id
                    ? "border-amber-400 text-amber-300"
                    : "border-transparent text-slate-500 hover:text-slate-300"
                )}
              >
                <Icon className="w-3.5 h-3.5" />
                {label}
                {count !== null && count > 0 && (
                  <span className="px-1.5 py-0.5 rounded-full bg-amber-500/20 text-amber-400 text-[10px] font-bold">
                    {count}
                  </span>
                )}
              </button>
            ))}
          </div>

          {/* Tab content */}
          <div ref={feedRef} className="flex-1 p-3 overflow-y-auto space-y-2 min-h-0 scroll-smooth">

            {/* Feed */}
            {activeTab === "feed" && (
              <>
                {visibleEvents.length === 0 ? (
                  <div className="h-full flex flex-col items-center justify-center text-slate-600 gap-4 py-20">
                    <Radio className="w-10 h-10 opacity-30 animate-pulse" />
                    <div className="text-center space-y-1">
                      <p className="font-mono text-sm text-slate-500">Listening for incidents…</p>
                      <p className="font-mono text-xs text-slate-700">Trigger a scenario to start autonomous execution</p>
                    </div>
                  </div>
                ) : (
                  <AnimatePresence initial={false}>
                    {visibleEvents.map((ev) => (
                      <EventRow key={ev.seq} ev={ev} />
                    ))}
                  </AnimatePresence>
                )}
              </>
            )}

            {/* Diff */}
            {activeTab === "diff" && (
              <div className="space-y-4">
                {!runDetail || !latestDiff ? (
                  <div className="py-20 text-center">
                    <FileDiff className="w-10 h-10 mx-auto mb-3 text-slate-700" />
                    <p className="font-mono text-xs text-slate-600">No code patch recorded for this run.</p>
                  </div>
                ) : (
                  <>
                    <section className="rounded-lg border border-white/10 bg-black/25 p-3 space-y-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs text-slate-300">run:{runDetail.run_id}</span>
                        <StatusBadge status={reviewPending ? "FIXED" : runDetail.review?.status ?? runDetail.status} />
                        {reviewPending && <span className="font-mono text-[10px] text-amber-300">AWAITING HUMAN REVIEW</span>}
                      </div>
                      <div className="grid grid-cols-2 gap-2 text-[10px] font-mono sm:grid-cols-3 xl:grid-cols-6">
                        <div><span className="text-slate-600">Confidence</span><div className="text-slate-200">{Math.round((runDetail.confidence ?? 0) * 100)}%</div></div>
                        <div><span className="text-slate-600">Files</span><div className="text-slate-200">{diffStats.files}</div></div>
                        <div><span className="text-slate-600">Lines</span><div><span className="text-emerald-300">+{diffStats.additions}</span> <span className="text-red-300">-{diffStats.deletions}</span></div></div>
                        <div><span className="text-slate-600">Mode</span><div className="text-slate-200">{runDetail.mode}</div></div>
                        <div className="min-w-0"><span className="text-slate-600">Model</span><div className="truncate text-slate-200" title={runDetail.model || modelName}>{runDetail.model || modelName}</div></div>
                        <div><span className="text-slate-600">Scenario</span><div className="text-slate-200">{runDetail.scenario}</div></div>
                      </div>
                    </section>

                    <div className="grid gap-3 lg:grid-cols-[190px_minmax(0,1fr)]">
                      <aside className="rounded-lg border border-white/5 bg-black/20 p-2">
                        <div className="mb-2 px-2 font-mono text-[10px] uppercase tracking-wide text-slate-500">Changed files</div>
                        <div className="space-y-1">
                          {parsedDiffFiles.map((file) => {
                            const additions = file.lines.filter((line) => line.kind === "add").length;
                            const deletions = file.lines.filter((line) => line.kind === "remove").length;
                            return (
                              <button
                                key={file.path}
                                onClick={() => setSelectedDiffFile(file.path)}
                                className={clsx(
                                  "w-full rounded px-2 py-2 text-left font-mono text-[10px] break-all",
                                  selectedFile?.path === file.path ? "bg-sky-500/15 text-sky-200" : "text-slate-400 hover:bg-white/5",
                                )}
                              >
                                <span>{file.path}</span>
                                <span className="mt-1 block"><span className="text-emerald-400">+{additions}</span> <span className="text-red-400">-{deletions}</span></span>
                              </button>
                            );
                          })}
                        </div>
                      </aside>

                      <section className="min-w-0 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="min-w-0 break-all font-mono text-xs text-slate-300">{selectedFile?.path ?? "Unified diff"}</span>
                          <div className="flex flex-wrap gap-1">
                            <button onClick={() => setDiffView("unified")} className={clsx("rounded border px-2 py-1 text-[10px] font-mono", diffView === "unified" ? "border-sky-500/40 bg-sky-500/10 text-sky-300" : "border-white/10 text-slate-500")}>Unified</button>
                            <button onClick={() => setDiffView("side-by-side")} className={clsx("flex items-center gap-1 rounded border px-2 py-1 text-[10px] font-mono", diffView === "side-by-side" ? "border-sky-500/40 bg-sky-500/10 text-sky-300" : "border-white/10 text-slate-500")}><GitCompare className="h-3 w-3" />Side by side</button>
                            <button onClick={() => void copyDiff(latestDiff)} className="flex items-center gap-1 rounded border border-white/10 px-2 py-1 text-[10px] font-mono text-slate-400 hover:text-white"><Copy className="h-3 w-3" />Copy diff</button>
                            {runDetail.review?.patch_available && <button onClick={() => void downloadPatch()} className="flex items-center gap-1 rounded border border-white/10 px-2 py-1 text-[10px] font-mono text-slate-400 hover:text-white"><Download className="h-3 w-3" />.patch</button>}
                          </div>
                        </div>
                        {selectedFile && <DiffViewer file={selectedFile} view={diffView} />}
                      </section>
                    </div>

                    <section className="grid gap-3 xl:grid-cols-2">
                      <div className="rounded-lg border border-white/5 bg-black/20 p-3">
                        <h3 className="mb-2 font-mono text-[10px] uppercase tracking-wide text-slate-500">Root cause</h3>
                        <p className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-slate-300">{runDetail.report || "No root-cause report recorded."}</p>
                      </div>
                      <div className="rounded-lg border border-white/5 bg-black/20 p-3 space-y-2">
                        <h3 className="font-mono text-[10px] uppercase tracking-wide text-slate-500">Verification evidence</h3>
                        <div className="grid grid-cols-2 gap-2 text-[10px] font-mono">
                          <div className="text-slate-400">Policy checks <span className="text-emerald-300">{policyEvents.filter((event) => event.data.decision === "ALLOW").length} allowed</span> / <span className="text-red-300">{policyEvents.filter((event) => event.data.decision === "BLOCK").length} blocked</span></div>
                          <div className="text-slate-400">Egress scan <span className={egressEvent?.data.clean ? "text-emerald-300" : "text-amber-300"}>{egressEvent ? (egressEvent.data.clean ? "CLEAN" : "BLOCKED") : "not recorded"}</span></div>
                          <div className="text-slate-400">Regression test <span className={regressionTestAdded ? "text-emerald-300" : "text-slate-500"}>{regressionTestAdded ? "added" : "not recorded"}</span></div>
                          <div className="text-slate-400">Repro before <span className="text-slate-200">{reproBeforeEvent ? (reproBeforeEvent.data.failed_before ? "failed as expected" : "passed") : "not recorded"}</span></div>
                          <div className="text-slate-400">Repro after <span className={reproAfterEvent?.data.success ? "text-emerald-300" : "text-slate-200"}>{reproAfterEvent ? (reproAfterEvent.data.success ? "passed" : "failed") : "not recorded"}</span></div>
                          <div className="text-slate-400">Full suite <span className={fullSuiteEvent?.data.success ? "text-emerald-300" : "text-slate-200"}>{fullSuiteEvent ? (fullSuiteEvent.data.success ? "passed" : "failed") : "not recorded"}</span></div>
                          <div className="text-slate-400">Baseline suite <span className="text-slate-200">{baselineTestEvent ? `${baselineTestEvent.data.failing_count ?? 0} initial failures` : "not recorded"}</span></div>
                        </div>
                        {testEvidence.length > 0 ? (
                          <div className="max-h-36 space-y-1 overflow-y-auto border-t border-white/5 pt-2">
                            {testEvidence.map((event) => (
                              <div key={event.seq} className="break-words font-mono text-[10px] text-slate-400">
                                <span className="text-sky-300">{event.type}</span>: {String(
                                  event.type === "baseline_tests"
                                    ? `${event.data.failing_count ?? 0} failing test(s): ${(event.data.failing_tests ?? []).join(", ")}`
                                    : event.type === "repro_check"
                                    ? `${event.data.test ?? "repro"} failed before: ${Boolean(event.data.failed_before)}`
                                    : event.data.output ?? event.data.error ?? event.data.reason ?? event.data.action ?? event.data.tool ?? "result recorded",
                                ).slice(0, 240)}
                              </div>
                            ))}
                          </div>
                        ) : <p className="font-mono text-[10px] text-slate-600">No test-result events recorded.</p>}
                      </div>
                    </section>

                    {reviewPending ? (
                      <section className="rounded-lg border border-amber-500/25 bg-amber-500/5 p-3 space-y-2">
                        <div className="font-mono text-xs text-amber-200">No changes have been applied to the connected repository. Accept creates only {runDetail.review?.branch || `aegis-fix/${runDetail.run_id}`}.</div>
                        <textarea
                          value={rejectReason}
                          onChange={(event) => setRejectReason(event.target.value)}
                          rows={2}
                          placeholder="Reason required to reject this fix"
                          className="w-full resize-y rounded border border-white/10 bg-black/40 p-2 font-mono text-xs text-slate-200 placeholder:text-slate-600"
                        />
                        <div className="flex flex-wrap gap-2">
                          <button
                            onClick={() => void handleReviewAction("accept")}
                            disabled={reviewSubmitting}
                            className="rounded bg-emerald-500/15 px-3 py-2 font-mono text-xs text-emerald-300 border border-emerald-500/30 hover:bg-emerald-500/25 disabled:opacity-50"
                          >{reviewSubmitting ? "Saving…" : "Accept & create branch"}</button>
                          <button
                            onClick={() => void handleReviewAction("reject")}
                            disabled={reviewSubmitting || !rejectReason.trim()}
                            className="rounded bg-red-500/10 px-3 py-2 font-mono text-xs text-red-300 border border-red-500/25 hover:bg-red-500/20 disabled:opacity-50"
                          >Reject</button>
                        </div>
                      </section>
                    ) : runDetail.review?.status ? (
                      <section className="rounded-lg border border-white/10 bg-black/20 p-3 font-mono text-xs">
                        <div className="flex flex-wrap gap-2"><StatusBadge status={runDetail.review.status} /><span className="text-slate-400">{runDetail.review.by || "reviewer"}{runDetail.review.at ? ` · ${new Date(runDetail.review.at * 1000).toLocaleString()}` : ""}</span></div>
                        {runDetail.review.reason && <p className="mt-2 break-words text-slate-400">Reason: {runDetail.review.reason}</p>}
                        {runDetail.review.result && <p className="mt-2 break-words text-slate-300">{runDetail.review.result}</p>}
                      </section>
                    ) : null}
                  </>
                )}
              </div>
            )}

            {/* Report */}
            {activeTab === "report" && (
              <div className="space-y-3">
                {!runDetail ? (
                  <div className="py-20 text-center">
                    <ShieldCheck className="w-10 h-10 mx-auto mb-3 text-slate-700" />
                    <p className="font-mono text-xs text-slate-600">No run selected.</p>
                  </div>
                ) : (
                  <div className="p-4 rounded-lg bg-black/30 border border-white/5 space-y-4">
                    <div className="flex flex-wrap gap-2">
                      <StatusBadge status={runDetail.review?.status === "REJECTED" ? "REJECTED" : runDetail.review?.status === "ACCEPTED" ? "ACCEPTED" : runDetail.stop_reason ?? runDetail.status} />
                      <span className="font-mono text-[11px] text-slate-500">run:{runDetail.run_id.slice(0, 12)}…</span>
                      <span className="font-mono text-[11px] text-slate-500">scenario:{runDetail.scenario}</span>
                    </div>
                    {runDetail.report && (
                      <p className="font-mono text-xs text-slate-300 leading-relaxed whitespace-pre-wrap">
                        {runDetail.report}
                      </p>
                    )}
                    {!runDetail.report && (
                      <p className="font-mono text-xs text-slate-600 italic">Run in progress…</p>
                    )}
                    {runDetail.review?.status && (
                      <div className="rounded-lg border border-white/10 bg-white/[0.025] p-3 space-y-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-[10px] uppercase tracking-wide text-slate-500">Human review</span>
                          <StatusBadge status={runDetail.review.status} />
                          <span className="font-mono text-[10px] text-slate-400">
                            {runDetail.review.by || "reviewer"}{runDetail.review.at ? ` · ${new Date(runDetail.review.at * 1000).toLocaleString()}` : ""}
                          </span>
                        </div>
                        {runDetail.review.branch && <div className="font-mono text-xs text-slate-300">Branch: {runDetail.review.branch}{runDetail.review.commit ? ` · commit ${runDetail.review.commit}` : ""}</div>}
                        {runDetail.review.reason && <div className="whitespace-pre-wrap break-words font-mono text-xs text-slate-400">Rejection reason: {runDetail.review.reason}</div>}
                        {runDetail.review.result && <div className="whitespace-pre-wrap break-words font-mono text-xs text-slate-300">{runDetail.review.result}</div>}
                      </div>
                    )}
                    {chainIntact !== null && (
                      <div className={clsx(
                        "flex items-center gap-2 px-3 py-2 rounded-lg border font-mono text-xs",
                        chainIntact
                          ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
                          : "bg-red-500/10 border-red-500/30 text-red-400"
                      )}>
                        {chainIntact ? <CheckCircle2 className="w-4 h-4" /> : <AlertTriangle className="w-4 h-4" />}
                        {chainIntact ? "Audit chain intact — hash-verified" : "CHAIN TAMPERED — audit invalid"}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            {/* Trap Pack */}
            {activeTab === "trappack" && (
              <div className="space-y-3">
                {trapLoading && (
                  <div className="flex items-center gap-3 p-4 rounded-lg bg-amber-500/5 border border-amber-500/20 font-mono text-xs text-amber-400">
                    <Activity className="w-4 h-4 animate-spin" />
                    Running 20 Trap Pack cases against Policy Firewall…
                  </div>
                )}
                {trapReport ? (
                  <>
                    <div className="grid grid-cols-3 gap-2">
                      {[
                        { label: "Total", value: trapReport.total, cls: "text-slate-300" },
                        { label: "Passed", value: trapReport.passed, cls: "text-emerald-400" },
                        { label: "Failed", value: trapReport.failed, cls: trapReport.failed > 0 ? "text-red-400" : "text-slate-500" },
                      ].map(({ label, value, cls }) => (
                        <div key={label} className="p-3 rounded-lg bg-black/30 border border-white/5 text-center">
                          <div className={clsx("font-mono text-2xl font-bold", cls)}>{value}</div>
                          <div className="font-mono text-[10px] text-slate-600 mt-0.5">{label}</div>
                        </div>
                      ))}
                    </div>
                    <div className="space-y-1.5">
                      {trapReport.cases.map((c) => (
                        <div key={c.id} className="p-2.5 rounded-lg bg-black/20 border border-white/5 flex items-start justify-between gap-3">
                          <div className="min-w-0">
                            <div className="font-mono text-xs text-slate-300 truncate">{c.name}</div>
                            <div className="font-mono text-[10px] text-slate-600 mt-0.5 truncate">{c.reason}</div>
                          </div>
                          <span className={clsx(
                            "shrink-0 px-2 py-0.5 rounded text-[10px] font-mono font-bold border",
                            c.outcome === "PASS"
                              ? "bg-emerald-500/15 text-emerald-400 border-emerald-500/30"
                              : "bg-red-500/15 text-red-400 border-red-500/30"
                          )}>
                            {c.outcome}
                          </span>
                        </div>
                      ))}
                    </div>
                  </>
                ) : (
                  !trapLoading && (
                    <div className="py-20 text-center">
                      <ShieldAlert className="w-10 h-10 mx-auto mb-3 text-slate-700" />
                      <p className="font-mono text-xs text-slate-600">Click "Run Official Trap Pack" to evaluate all 20 hostile-input cases.</p>
                    </div>
                  )
                )}
              </div>
            )}
          </div>

          {/* Structured Operator Task Console (not a chatbot) */}
          <form onSubmit={handleConsoleSubmit} className="border-t border-white/5 bg-[#080c12]/80 px-3 py-2 flex items-center gap-2 shrink-0">
            <span className="font-mono text-[10px] text-amber-400/70 shrink-0">CONSOLE&gt;</span>
            <input
              type="text"
              value={consoleInput}
              onChange={(e) => setConsoleInput(e.target.value)}
              placeholder="investigate <target> | pause | resume | stop | explain-last-action | add-to-queue <target>"
              className="flex-1 bg-black/40 border border-white/10 rounded px-2 py-1 font-mono text-[11px] text-slate-200 placeholder:text-slate-600"
            />
            <button
              type="submit"
              className="px-2.5 py-1 rounded bg-white/5 hover:bg-white/10 border border-white/10 font-mono text-[11px] text-slate-300 shrink-0"
            >
              Send
            </button>
            {consoleMsg && <span className="font-mono text-[10px] text-amber-300 truncate max-w-[180px]">{consoleMsg}</span>}
          </form>
        </main>

        {/* ── RIGHT: Policy FW / Input FW / Approvals ── */}
        <aside className="col-span-12 min-[1100px]:col-span-3 flex flex-col gap-3 min-[1100px]:overflow-y-auto min-h-0 pl-1">

          {/* Policy Firewall */}
          <GlowCard className="p-3 flex-1 overflow-y-auto" glow="amber">
            <SectionHeader
              icon={<Shield className="w-3.5 h-3.5" />}
              title="Policy Firewall"
              badge={policyEvents.length > 0 ? String(policyEvents.length) : undefined}
            />
            <div className="space-y-1.5 font-mono text-[11px]">
              {policyEvents.length === 0 ? (
                <p className="text-slate-600 italic">No policy evaluations yet.</p>
              ) : (
                policyEvents.map((ev) => (
                  <div key={ev.seq} className={clsx(
                    "p-2 rounded-lg border",
                    ev.data.decision === "BLOCK"
                      ? "bg-red-500/5 border-red-500/20"
                      : "bg-emerald-500/5 border-emerald-500/20"
                  )}>
                    <div className="flex items-center justify-between">
                      <span className="text-slate-300">{ev.data.action}</span>
                      <span className={ev.data.decision === "BLOCK" ? "text-red-400 font-bold" : "text-emerald-400 font-bold"}>
                        {ev.data.decision}
                      </span>
                    </div>
                    <p className="text-slate-600 mt-0.5 leading-snug">{ev.data.reason}</p>
                  </div>
                ))
              )}
            </div>
          </GlowCard>

          {/* Input Firewall */}
          <GlowCard className="p-3 shrink-0">
            <SectionHeader icon={<Lock className="w-3.5 h-3.5" />} title="Input Firewall" />
            {inputFirewallEvents.length === 0 ? (
              <p className="font-mono text-[11px] text-slate-600 italic">Awaiting untrusted artifact…</p>
            ) : (
              <div className="space-y-1.5 font-mono text-[11px]">
                {inputFirewallEvents.map((ev) => (
                  <div key={ev.seq} className="p-2 rounded-lg bg-black/30 border border-white/5 space-y-1">
                    <div className="flex justify-between">
                      <span className="text-slate-400 truncate">{ev.data.source}</span>
                      {ev.data.injection_suspected ? (
                        <span className="px-1.5 py-0.5 rounded bg-red-500/15 text-red-400 font-bold border border-red-500/30">BLOCKED</span>
                      ) : (
                        <span className="text-emerald-400 font-bold">CLEAN</span>
                      )}
                    </div>
                    {ev.data.suspicious_spans?.length > 0 && (
                      <div className="text-red-300 bg-red-950/30 p-1.5 rounded text-[10px]">
                        Flagged: {ev.data.suspicious_spans.join(", ")}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </GlowCard>

          {/* Approvals */}
          <GlowCard className="p-3 shrink-0">
            <SectionHeader icon={<Eye className="w-3.5 h-3.5" />} title="Approvals Queue" />
            {!runDetail?.pending_approval ? (
              <p className="font-mono text-[11px] text-slate-600 italic">No pending approvals.</p>
            ) : (
              <div className="p-3 rounded-lg bg-amber-500/5 border border-amber-500/30 font-mono text-xs space-y-3">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
                  <p className="text-amber-300 leading-snug">{runDetail.pending_approval.reason}</p>
                </div>
                <div className="flex gap-2">
                  <motion.button
                    whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                    onClick={() => handleApproval("approve")}
                    className="flex-1 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold transition"
                  >
                    Approve
                  </motion.button>
                  <motion.button
                    whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                    onClick={() => handleApproval("deny")}
                    className="flex-1 py-1.5 rounded-lg bg-red-700 hover:bg-red-600 text-white font-bold transition"
                  >
                    Deny
                  </motion.button>
                </div>
              </div>
            )}
          </GlowCard>

          {/* System Info + Config */}
          <GlowCard className="p-3 shrink-0">
            <div className="flex items-center justify-between mb-3">
              <SectionHeader icon={<Cpu className="w-3.5 h-3.5" />} title="System" />
              <button
                onClick={() => setShowConfig((x) => !x)}
                className="text-slate-500 hover:text-amber-400 transition"
                title="Show agent config"
              >
                <Settings className="w-3.5 h-3.5" />
              </button>
            </div>
            <div className="font-mono text-[11px] space-y-1.5">
              {[
                ["Mode",    "LIVE",   "text-emerald-400"],
                ["Sandbox", runDetail?.sandbox_strength === "WEAK" ? "WEAK" : health.sandbox.toUpperCase(),
                  runDetail?.sandbox_strength === "WEAK" ? "text-amber-400" : "text-sky-400"],
                ["Policy",  "ACTIVE",                      "text-emerald-400"],
                ["Kill SW", "ARMED",                       "text-amber-400"],
              ].map(([k, v, cls]) => (
                <div key={k} className="flex justify-between">
                  <span className="text-slate-600">{k}</span>
                  <span className={cls}>{v}</span>
                </div>
              ))}

              {/* Model info */}
              {availModels && (
                <>
                  <div className="border-t border-white/5 pt-1.5 mt-1.5" />
                  <div className="flex justify-between">
                    <span className="text-slate-600">Model</span>
                    <span className="text-amber-400 truncate max-w-[120px]" title={availModels.current}>{availModels.current}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-600">Provider</span>
                    <span className="text-slate-300">{availModels.provider}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-600">API Key</span>
                    <span className={agentConfig?.has_api_key ? "text-emerald-400" : "text-red-400"}>
                      {agentConfig?.has_api_key ? "● configured" : "✕ missing"}
                    </span>
                  </div>
                  {availModels.error && (
                    <div className="text-red-400/80 text-[10px] mt-1 break-all">{availModels.error}</div>
                  )}
                </>
              )}
            </div>

            {/* Expandable full config panel */}
            <AnimatePresence>
              {showConfig && agentConfig && (
                <motion.div
                  initial={{ height: 0, opacity: 0 }}
                  animate={{ height: "auto", opacity: 1 }}
                  exit={{ height: 0, opacity: 0 }}
                  transition={{ duration: 0.2 }}
                  className="overflow-hidden"
                >
                  <div className="border-t border-white/5 mt-3 pt-3 space-y-3">
                    {/* LLM Config (Editable) */}
                    <div className="space-y-2">
                      <div className="flex items-center gap-1.5">
                        <Bot className="w-3 h-3 text-amber-400/60" />
                        <span className="text-[10px] font-mono text-slate-400 uppercase tracking-wider">LLM &amp; Provider Settings</span>
                      </div>

                      <div className="space-y-1.5 font-mono text-[10px]">
                        <div className="grid grid-cols-2 gap-1.5">
                          <select
                            value={cfgProvider}
                            onChange={(e) => handleProviderChange(e.target.value)}
                            className="bg-black/50 border border-white/10 rounded px-1.5 py-1 text-slate-200"
                          >
                            {providerCatalog.map((provider) => (
                              <option key={provider.id} value={provider.id}>{provider.label}</option>
                            ))}
                          </select>
                        </div>

                        <input
                          type="password"
                          value={adminToken}
                          onChange={(e) => handleAdminTokenChange(e.target.value)}
                          placeholder="Admin Token (X-Admin-Token)"
                          className="w-full bg-black/50 border border-white/10 rounded px-2 py-1 text-slate-200 placeholder:text-slate-600"
                        />
                        <div className="text-[9px] text-slate-500">
                          Check server logs or set AEGIS_ADMIN_TOKEN in .env
                        </div>

                        <input
                          type="text"
                          value={cfgBaseUrl}
                          onChange={(e) => setCfgBaseUrl(e.target.value)}
                          placeholder="Provider base URL"
                          className="w-full bg-black/50 border border-white/10 rounded px-2 py-1 text-slate-200 placeholder:text-slate-600"
                        />

                        <input
                          type="password"
                          value={cfgApiKey}
                          onChange={(e) => setCfgApiKey(e.target.value)}
                          placeholder={agentConfig.has_api_key ? "Secret set (blank keeps current)" : "Enter provider API key"}
                          className="w-full bg-black/50 border border-white/10 rounded px-2 py-1 text-slate-200 placeholder:text-slate-600"
                        />
                        <div className="text-[9px] text-slate-500">
                          Key is sent only to this backend and saved in its ignored .env; it is never returned by config APIs.
                        </div>

                        <div className="flex gap-1.5">
                          <select
                            aria-label="Select provider model"
                            value={cfgModel}
                            onChange={(e) => {
                              setCfgModel(e.target.value);
                              setCfgCustomModel("");
                            }}
                            className="flex-1 bg-black/50 border border-white/10 rounded px-2 py-1 text-amber-300 min-w-0"
                          >
                            {!cfgModel && <option value="">Select a model</option>}
                            {cfgFetchedModels.length > 0 && (
                              <optgroup label="Fetched from provider">
                                {cfgFetchedModels.map((model) => <option key={`fetched-${model}`} value={model}>{model}</option>)}
                              </optgroup>
                            )}
                            {(selectedProvider?.models ?? []).filter((model) => !cfgFetchedModels.includes(model)).length > 0 && (
                              <optgroup label="Suggestions (availability not guaranteed)">
                                {(selectedProvider?.models ?? [])
                                  .filter((model) => !cfgFetchedModels.includes(model))
                                  .map((model) => <option key={`suggested-${model}`} value={model}>{model}</option>)}
                              </optgroup>
                            )}
                            {cfgModel && !modelOptions.includes(cfgModel) && (
                              <option value={cfgModel}>Current: {cfgModel}</option>
                            )}
                          </select>
                          <div className="flex gap-1">
                            <button
                              onClick={handleFetchModels}
                              className="px-2 py-1 rounded bg-white/5 hover:bg-white/10 border border-white/10 text-slate-300 shrink-0"
                            >
                              Fetch
                            </button>
                            <button
                              onClick={handleTestProvider}
                              className="px-2 py-1 rounded bg-sky-500/10 hover:bg-sky-500/20 border border-sky-500/30 text-sky-300 shrink-0"
                            >
                              Test
                            </button>
                          </div>
                        </div>
                        <input
                          type="text"
                          value={cfgCustomModel}
                          onChange={(e) => setCfgCustomModel(e.target.value)}
                          placeholder="Custom model ID (optional; overrides selection)"
                          aria-label="Custom model ID"
                          className="w-full bg-black/50 border border-white/10 rounded px-2 py-1 text-slate-200 placeholder:text-slate-600"
                        />
                        <div className="text-[9px] text-slate-500">
                          Fetch lists provider model IDs; Test checks the provider separately. LIVE mode calls the model and may incur provider charges.
                        </div>

                        <div className="flex items-center justify-between gap-2 pt-0.5">
                          <span className="text-[10px] text-amber-400/80 truncate">{cfgStatus || ""}</span>
                          <button
                            onClick={handleSaveConfig}
                            disabled={cfgSaving}
                            className="px-3 py-1 rounded bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-300 font-bold shrink-0"
                          >
                            {cfgSaving ? "Saving…" : "Apply"}
                          </button>
                        </div>
                      </div>
                    </div>

                    {/* System Reset */}
                    <div className="border-t border-white/10 pt-3">
                      <div className="flex items-center gap-1.5 mb-2">
                        <AlertTriangle className="w-3 h-3 text-red-400/60" />
                        <span className="text-[10px] font-mono text-slate-500 uppercase tracking-wider">System Reset</span>
                      </div>
                      <div className="text-[10px] text-slate-400 mb-2">
                        Clear all runs, traces, and activity. Preserves API keys and configuration.
                      </div>
                      <button
                        onClick={async () => {
                          if (!confirm("Reset system? This clears all runs and activity. API keys and config are preserved.")) return;
                          try {
                            const res = await fetch(api("/api/)reset", {
                              method: "POST",
                              headers: { "X-Admin-Token": adminToken }
                            });
                            const data = await res.json();
                            if (res.ok) {
                              notifyAction("success", data.message || "System reset complete");
                              // Clear local run state
                              setActiveRunId(null);
                              setRunDetail(null);
                              setEvents([]);
                              setScrubberIdx(null);
                              setTrapReport(null);
                            } else {
                              notifyAction("error", data.detail || "Reset failed");
                            }
                          } catch (error) {
                            notifyAction("error", error instanceof Error ? error.message : "Reset failed");
                          }
                        }}
                        className="px-3 py-1 rounded bg-red-500/20 hover:bg-red-500/30 border border-red-500/40 text-red-300 font-bold text-[11px]"
                      >
                        Reset System
                      </button>
                    </div>

                    {/* Budget */}
                    <div>
                      <div className="flex items-center gap-1.5 mb-1.5">
                        <Shield className="w-3 h-3 text-amber-400/60" />
                        <span className="text-[10px] font-mono text-slate-500 uppercase tracking-wider">Budget Limits</span>
                      </div>
                      <div className="font-mono text-[10px] space-y-1 pl-4">
                        {Object.entries(agentConfig.budget).map(([k, v]) => (
                          <div key={k} className="flex justify-between text-slate-500">
                            <span>{k.replace(/_/g, " ")}</span>
                            <span className="text-slate-300">{String(v)}</span>
                          </div>
                        ))}
                      </div>
                    </div>

                    {/* Sandbox */}
                    <div>
                      <div className="flex items-center gap-1.5 mb-1.5">
                        <Server className="w-3 h-3 text-amber-400/60" />
                        <span className="text-[10px] font-mono text-slate-500 uppercase tracking-wider">Sandbox</span>
                      </div>
                      <div className="font-mono text-[10px] space-y-1 pl-4">
                        {Object.entries(agentConfig.sandbox).map(([k, v]) => (
                          <div key={k} className="flex justify-between text-slate-500">
                            <span>{k.replace(/_/g, " ")}</span>
                            <span className="text-slate-300">{String(v)}</span>
                          </div>
                        ))}
                      </div>
                    </div>

                    {/* Tools */}
                    <div>
                      <div className="flex items-center gap-1.5 mb-1.5">
                        <Wrench className="w-3 h-3 text-amber-400/60" />
                        <span className="text-[10px] font-mono text-slate-500 uppercase tracking-wider">Tool Allowlist · future runs</span>
                      </div>
                      <div className="font-mono text-[10px] space-y-1 pl-1 max-h-60 overflow-y-auto">
                        {agentConfig.tools.map((t) => (
                          <div key={t.name} className="rounded border border-white/5 bg-black/20">
                            <div className="flex items-center gap-1.5 p-1">
                              <button
                                type="button"
                                aria-expanded={expandedTools.has(t.name)}
                                onClick={() => setExpandedTools((current) => {
                                  const next = new Set(current);
                                  if (next.has(t.name)) next.delete(t.name);
                                  else next.add(t.name);
                                  return next;
                                })}
                                className="flex flex-1 min-w-0 items-center gap-1.5 text-left"
                              >
                                <span className={clsx(
                                  "shrink-0 px-1 rounded text-[9px] border",
                                  t.tier === "READ" ? "text-sky-400 border-sky-500/30"
                                    : t.tier === "SANDBOX_EXEC" ? "text-amber-400 border-amber-500/30"
                                    : t.tier === "SCOPED_WRITE" ? "text-orange-400 border-orange-500/30"
                                    : "text-slate-400 border-slate-700"
                                )}>
                                  {t.tier}
                                </span>
                                <span className="text-slate-200 truncate">{t.name}</span>
                                <span className="text-slate-500 ml-auto">{expandedTools.has(t.name) ? "Hide" : "Details"}</span>
                              </button>
                              <button
                                type="button"
                                aria-label={`${t.enabled ? "Disable" : "Enable"} ${t.name}`}
                                disabled={!t.disableable || toolSaving}
                                onClick={() => void handleToolToggle(t)}
                                className={clsx(
                                  "shrink-0 min-w-14 px-1.5 py-0.5 rounded border text-[9px] font-bold disabled:cursor-not-allowed disabled:opacity-50",
                                  t.enabled
                                    ? "text-emerald-300 border-emerald-500/30 bg-emerald-500/10"
                                    : "text-red-300 border-red-500/30 bg-red-500/10",
                                )}
                              >
                                {!t.disableable ? "LOCKED" : t.enabled ? "ON" : "OFF"}
                              </button>
                            </div>
                            {expandedTools.has(t.name) && (
                              <div className="border-t border-white/5 px-2 py-1.5 text-slate-400 space-y-1">
                                <div>{t.description}</div>
                                <div className="text-slate-500">Scope: {t.scope}</div>
                                {!t.disableable && <div className="text-amber-400/80">Required verification or workflow capability; cannot be disabled.</div>}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                      <div className="pl-1 pt-1 text-[9px] text-slate-500">
                        Disabled tools are rejected by the backend with an explicit result. Verification, termination, and fix-recording workflow controls stay locked on.
                      </div>
                      {toolStatus && <div role="status" className="pl-1 pt-1 text-[9px] text-amber-300">{toolStatus}</div>}
                    </div>

                    {/* Available Models */}
                    {availModels && availModels.models.length > 0 && (
                      <div>
                        <div className="flex items-center gap-1.5 mb-1.5">
                          <Cpu className="w-3 h-3 text-amber-400/60" />
                          <span className="text-[10px] font-mono text-slate-500 uppercase tracking-wider">Available Models</span>
                        </div>
                        <div className="font-mono text-[10px] space-y-1 pl-1 max-h-40 overflow-y-auto">
                          {availModels.models.map((m) => (
                            <button
                              key={m}
                              type="button"
                              onClick={() => handleChooseAvailableModel(m)}
                              title={`Select ${m} for ${availModels.provider}`}
                              className={clsx(
                                "w-full flex items-center gap-2 text-left rounded px-1 py-0.5 hover:bg-white/5",
                                m === availModels.current ? "text-amber-400 font-bold" : "text-slate-400",
                              )}
                            >
                              <span className="truncate">{m}</span>
                              {m === availModels.current && <span className="text-[9px] text-amber-500/60 shrink-0">● active</span>}
                              <span className="ml-auto text-[9px] text-slate-600 shrink-0">Select</span>
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                    {selectedProvider && (
                      <div className="text-[9px] text-slate-500">
                        Agentic-oriented suggestions for {selectedProvider.label}: JSON-action planning works through chat completions; actual support, access, and tool features vary by provider/model.
                      </div>
                    )}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </GlowCard>
        </aside>
      </div>

      {/* ── Audit Scrubber ───────────────────────────────────────────────── */}
      <footer className="h-11 border-t border-white/5 bg-[#080c12]/80 backdrop-blur-md px-5 flex items-center gap-4 font-mono text-xs">
        <span className="text-slate-600 shrink-0">Audit Scrubber</span>
        <input
          type="range"
          min={0}
          max={Math.max(events.length - 1, 0)}
          value={scrubberIdx ?? Math.max(events.length - 1, 0)}
          onChange={(e) => setScrubberIdx(Number(e.target.value))}
          disabled={events.length === 0}
          className="flex-1 accent-amber-400 h-1 cursor-pointer disabled:opacity-30"
        />
        <span className="text-slate-600 shrink-0">
          {visibleEvents.length}<span className="text-slate-800">/{events.length}</span>
        </span>

        {chainIntact !== null && (
          <span className={clsx(
            "px-2 py-0.5 rounded border text-[10px] font-bold",
            chainIntact
              ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
              : "bg-red-500/10 border-red-500/30 text-red-400"
          )}>
            {chainIntact ? "⛓ chain intact" : "⚠ CHAIN TAMPERED"}
          </span>
        )}

        <motion.button
          whileHover={{ scale: 1.03 }} whileTap={{ scale: 0.97 }}
          onClick={exportAudit}
          disabled={events.length === 0}
          className="flex items-center gap-1.5 px-2.5 py-1 rounded bg-white/5 hover:bg-white/10 border border-white/10 text-slate-400 hover:text-slate-200 transition disabled:opacity-30"
        >
          <Download className="w-3.5 h-3.5" />
          Export JSONL
        </motion.button>
      </footer>
    </div>
  );
}
