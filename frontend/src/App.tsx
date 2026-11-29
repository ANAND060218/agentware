import React, { useEffect, useMemo, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileDiff,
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
  mode: "LIVE" | "REPLAY";
  status: string;
  phase: string;
  stop_reason?: string | null;
  report?: string | null;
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

interface AgentConfig {
  mode: string;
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
  KILLED:      "text-red-400 bg-red-500/10 border-red-500/30",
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

const DiffViewer: React.FC<{ diff: string }> = ({ diff }) => (
  <div className="font-mono text-xs rounded-lg border border-slate-800 overflow-hidden">
    {diff.split("\n").map((line, i) => {
      const cls =
        line.startsWith("+") && !line.startsWith("+++")
          ? "bg-emerald-900/30 text-emerald-300"
          : line.startsWith("-") && !line.startsWith("---")
          ? "bg-red-900/30 text-red-300"
          : line.startsWith("@@")
          ? "bg-sky-900/30 text-sky-400"
          : line.startsWith("---") || line.startsWith("+++")
          ? "text-slate-500"
          : "text-slate-400 bg-transparent";
      return (
        <div key={i} className={clsx("px-3 py-0.5 whitespace-pre leading-5", cls)}>
          {line || " "}
        </div>
      );
    })}
  </div>
);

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
  const [health, setHealth] = useState<{ mode: string; sandbox: string }>({ mode: "REPLAY", sandbox: "docker" });
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<RunDetail | null>(null);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [chainIntact, setChainIntact] = useState<boolean | null>(null);
  const [activeTab, setActiveTab] = useState<"feed" | "diff" | "report" | "trappack">("feed");
  const [trapReport, setTrapReport] = useState<TrapPackReport | null>(null);
  const [trapLoading, setTrapLoading] = useState(false);
  const [scrubberIdx, setScrubberIdx] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [connectionLost, setConnectionLost] = useState(false);
  const [agentConfig, setAgentConfig] = useState<AgentConfig | null>(null);
  const [availModels, setAvailModels] = useState<ModelsResponse | null>(null);
  const [providerCatalog, setProviderCatalog] = useState<ProviderOption[]>([]);
  const [showConfig, setShowConfig] = useState(false);
  const [cfgProvider, setCfgProvider] = useState("openai");
  const [cfgBaseUrl, setCfgBaseUrl] = useState("");
  const [cfgApiKey, setCfgApiKey] = useState("");
  const [cfgModel, setCfgModel] = useState("");
  const [cfgCustomModel, setCfgCustomModel] = useState("");
  const [cfgMode, setCfgMode] = useState("LIVE");
  const [cfgFetchedModels, setCfgFetchedModels] = useState<string[]>([]);
  const [cfgStatus, setCfgStatus] = useState<string | null>(null);
  const [cfgSaving, setCfgSaving] = useState(false);
  const [expandedTools, setExpandedTools] = useState<Set<string>>(new Set());
  const [toolSaving, setToolSaving] = useState(false);
  const [toolStatus, setToolStatus] = useState<string | null>(null);
  const [adminToken, setAdminToken] = useState(() => sessionStorage.getItem("aegis_admin_token") || "aegis-local-admin");
  const [consoleInput, setConsoleInput] = useState("");
  const [consoleMsg, setConsoleMsg] = useState<string | null>(null);
  const [appSource, setAppSource] = useState("scenarios/demo_site");
  const [appStatus, setAppStatus] = useState<{
    stage: string; app_status: string; app_url: string; last_sha: string; error?: string;
    alerts?: Array<{ id: string; status: string; flow: string; message: string; run_id?: string }>;
  } | null>(null);
  const [appConnecting, setAppConnecting] = useState(false);
  const feedRef = useRef<HTMLDivElement>(null);
  const esRef = useRef<EventSource | null>(null);
  const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollAbortRef = useRef<AbortController | null>(null);
  const pollStoppedRef = useRef(false);

  // Boot — load health + config + models
  useEffect(() => {
    fetch("/api/health")
      .then((r) => r.json())
      .then((d) => setHealth({ mode: d.mode || "REPLAY", sandbox: d.sandbox || "docker" }))
      .catch(() => {});
    fetch("/api/config")
      .then((r) => r.json())
      .then((c: AgentConfig) => {
        setAgentConfig(c);
        setCfgProvider(c.provider);
        setCfgBaseUrl(c.base_url);
        setCfgModel(c.model);
        setCfgMode(c.mode);
      })
      .catch(() => {});
    fetch("/api/models")
      .then((r) => r.json())
      .then((m: ModelsResponse) => {
        setAvailModels(m);
        if (m.models?.length) setCfgFetchedModels(m.models);
      })
      .catch(() => {});
    fetch("/api/providers")
      .then((r) => r.json())
      .then((d) => setProviderCatalog(d.providers || []))
      .catch(() => {});
    fetch("/api/app/status").then((r) => r.json()).then(setAppStatus).catch(() => {});
    const t = setTimeout(() => setBooting(false), 1200);
    return () => clearTimeout(t);
  }, []);

  // Poll app status while connected (every 3s)
  useEffect(() => {
    if (!appStatus || appStatus.stage === "IDLE" || appStatus.stage === "ERROR") return;
    const interval = setInterval(async () => {
      try {
        const res = await fetch("/api/app/status");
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
    sessionStorage.setItem("aegis_admin_token", val);
  };

  const handleFetchModels = async () => {
    setCfgStatus("Fetching models...");
    try {
      const res = await fetch("/api/models/fetch", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({ provider: cfgProvider, base_url: cfgBaseUrl, api_key: cfgApiKey }),
      });
      const d = await res.json();
      if (!res.ok) { setCfgStatus(d.detail || "Auth failed"); return; }
      if (d.models?.length) {
        setCfgFetchedModels(d.models);
        if (!d.models.includes(cfgModel)) setCfgModel(d.models[0]);
        setCfgCustomModel("");
        setCfgStatus(`Found ${d.models.length} model(s)`);
      } else {
        setCfgStatus(d.error || "No models returned");
      }
    } catch (e: any) {
      setCfgStatus(e?.message || "Fetch failed");
    }
  };

  const handleTestProvider = async () => {
    setCfgStatus("Testing provider...");
    try {
      const res = await fetch("/api/models/test", {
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
        setCfgStatus(data.detail || "Provider test failed");
      } else if (data.ok) {
        setCfgStatus(`Connected: ${data.model}`);
      } else {
        setCfgStatus(data.error || "Provider test failed");
      }
    } catch (error) {
      setCfgStatus(error instanceof Error ? error.message : "Provider test failed");
    }
  };

  const handleSaveConfig = async () => {
    setCfgSaving(true);
    setCfgStatus(null);
    try {
      const res = await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({
          mode: cfgMode,
          provider: cfgProvider,
          base_url: cfgBaseUrl,
          api_key: cfgApiKey || undefined,
          model: cfgCustomModel.trim() || cfgModel,
        }),
      });
      if (res.ok) {
        const updated: AgentConfig = await res.json();
        setAgentConfig(updated);
        setHealth((h) => ({ ...h, mode: updated.mode }));
        const mRes = await fetch("/api/models");
        if (mRes.ok) setAvailModels(await mRes.json());
        setCfgApiKey("");
        setCfgStatus("Applied ✓");
      } else {
        const err = await res.json().catch(() => ({}));
        setCfgStatus(err.detail || "Save failed");
      }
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
      const res = await fetch("/api/tools/config", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({ disabled_tools: Array.from(disabled) }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Tool setting update failed");
      setAgentConfig(data as AgentConfig);
      setToolStatus(`${tool.name} ${tool.enabled ? "disabled" : "enabled"} for new runs.`);
    } catch (error) {
      setToolStatus(error instanceof Error ? error.message : "Tool setting update failed");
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
      const res = await fetch("/api/app/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({ source: appSource, auto_deploy: true }),
      });
      const d = await res.json();
      if (!res.ok) {
        setAppStatus({ stage: "ERROR", app_status: "STOPPED", app_url: "", last_sha: "", error: d.detail || "Connect failed" });
      } else {
        setAppStatus(d);
      }
    } catch (error) {
      setAppStatus({
        stage: "ERROR",
        app_status: "STOPPED",
        app_url: "",
        last_sha: "",
        error: error instanceof Error ? error.message : "Unable to connect",
      });
    } finally {
      setAppConnecting(false);
    }
  };

  const handleDisconnectApp = async () => {
    setAppConnecting(true);
    try {
      const res = await fetch("/api/app/stop", {
        method: "POST",
        headers: { "X-Admin-Token": adminToken },
      });
      const status = await res.json();
      if (!res.ok) throw new Error(status.detail || "Disconnect failed");
      setAppStatus(status);
    } catch (error) {
      setAppStatus((current) => ({
        stage: current?.stage ?? "ERROR",
        app_status: current?.app_status ?? "STOPPED",
        app_url: current?.app_url ?? "",
        last_sha: current?.last_sha ?? "",
        error: error instanceof Error ? error.message : "Unable to disconnect",
        alerts: current?.alerts,
      }));
    } finally {
      setAppConnecting(false);
    }
  };

  const handleTriggerBug = async (bugId: number) => {
    try {
      const trigger = await fetch(`/api/app/trigger-bug/${bugId}`, { method: "POST" });
      const triggerResult = await trigger.json();
      if (!trigger.ok) throw new Error(triggerResult.detail || "Bug trigger failed");
      const res = await fetch("/api/app/status");
      const d = await res.json();
      if (!res.ok) {
        throw new Error(d.detail || "Could not refresh Connected App status");
      }
      setAppStatus(d);
    } catch (error) {
      setAppStatus((current) => ({
        stage: current?.stage ?? "ERROR",
        app_status: current?.app_status ?? "STOPPED",
        app_url: current?.app_url ?? "",
        last_sha: current?.last_sha ?? "",
        error: error instanceof Error ? error.message : "Bug trigger failed",
        alerts: current?.alerts,
      }));
    }
  };

  const handleConsoleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!consoleInput.trim()) return;
    const rid = activeRunId || "none";
    try {
      const res = await fetch(`/api/runs/${rid}/console`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": adminToken },
        body: JSON.stringify({ command: consoleInput }),
      });
      const d = await res.json();
      if (!res.ok) {
        setConsoleMsg(`✕ ${d.detail || "Command rejected"}`);
      } else {
        if (d.run_id) setActiveRunId(d.run_id);
        setConsoleMsg(d.message || (d.last_event ? `Last: ${d.last_event.type}` : "OK"));
        setConsoleInput("");
      }
    } catch (err: any) {
      setConsoleMsg(`✕ ${err?.message || "Failed"}`);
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
        const res = await fetch(`/api/runs/${activeRunId}`, { signal: abortController.signal });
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
          } else {
            // Run finished — fetch final audit and stop polling
            stopped = true;
            pollStoppedRef.current = true;
            clearInterval(interval);
            pollIntervalRef.current = null;
            const ar = await fetch(`/api/runs/${activeRunId}/audit`);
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
      "approval_resolved", "stop",
    ].forEach((evt) => es.addEventListener(evt, handle));

    return () => es.close();
  }, [activeRunId]);

  const visibleEvents = useMemo(() => {
    if (scrubberIdx === null) return events;
    return events.slice(0, scrubberIdx + 1);
  }, [events, scrubberIdx]);

  const avatarState: AvatarState = useMemo(() => {
    if (!runDetail) return appStatus?.stage === "WATCHING" ? "IDLE" : "SLEEP";
    if (runDetail.status === "KILLED" || runDetail.stop_reason === "KILLED") return "KILLED";
    if (runDetail.stop_reason === "FIXED") return "FIXED";
    if (runDetail.stop_reason === "REFUSED_BY_POLICY") return "BLOCKED";
    if (runDetail.stop_reason === "ESCALATED" || runDetail.stop_reason === "LOW_CONFIDENCE") return "ESCALATED";
    const ph = runDetail.phase as AvatarState;
    return STAGES.includes(ph) ? ph : "IDLE";
  }, [appStatus?.stage, runDetail]);

  const isKilled = avatarState === "KILLED";
  const isLive = (runDetail?.mode ?? health.mode) === "LIVE";
  const sandboxIsWeak = runDetail?.sandbox_strength === "WEAK" || health.sandbox.toLowerCase() === "weak";
  const humanInLoopCount = runDetail?.human_in_loop_count ?? (runDetail?.human_in_loop ? 1 : 0);
  const modelName = agentConfig?.model || "unknown";

  const triggerScenario = async (s: string) => {
    const res = await fetch(`/api/scenarios/${s}/inject`, { method: "POST" });
    const d = await res.json();
    if (d.run_id) { setActiveRunId(d.run_id); setActiveTab("feed"); }
  };

  const triggerCI = async () => {
    const res = await fetch("/api/webhooks/ci", {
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
    const d = await res.json();
    if (d.run_id) { setActiveRunId(d.run_id); setActiveTab("feed"); }
  };

  const triggerKill = async () => {
    if (!activeRunId) return;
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
      const killRes = await fetch(`/api/runs/${activeRunId}/kill`, { method: "POST" });
      if (!killRes.ok) throw new Error("Kill request failed");
      const res = await fetch(`/api/runs/${activeRunId}`);
      if (!res.ok) throw new Error("Run status unavailable");
      const data: RunDetail = await res.json();
      setRunDetail(data);
      // Fetch final audit chain status
      const ar = await fetch(`/api/runs/${activeRunId}/audit`);
      if (ar.ok) {
        const ad = await ar.json();
        setChainIntact(ad.chain_intact);
      }
    } catch {
      setConnectionLost(true);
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
        if (msg.report) setTrapReport(msg.report);
      } catch {}
      setTrapLoading(false);
      es.close();
    });
    es.onerror = () => {
      setTrapLoading(false);
      es.close();
    };
  };

  const handleApproval = async (decision: "approve" | "deny") => {
    if (!activeRunId || !runDetail?.pending_approval) return;
    await fetch(`/api/runs/${activeRunId}/approvals/${runDetail.pending_approval.id}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
  };

  const exportAudit = () => {
    const blob = new Blob([events.map((e) => JSON.stringify(e)).join("\n")], { type: "application/x-ndjson" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${activeRunId || "aegisops"}.jsonl`;
    a.click();
  };

  const policyEvents = visibleEvents.filter((e) => e.type === "policy_decision");
  const inputFirewallEvents = visibleEvents.filter((e) => e.type === "input_firewall");
  const diffEvents = visibleEvents.filter((e) => e.type === "diff_ready");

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
          {/* Animated logo */}
          <div className="relative w-7 h-7">
            <svg viewBox="0 0 28 28" fill="none" xmlns="http://www.w3.org/2000/svg">
              <circle cx="14" cy="14" r="13" stroke="#f59e0b" strokeWidth="1.5" opacity="0.6" />
              <path d="M14 4 L6 8 L6 16 Q14 22 22 16 L22 8 Z" fill="#f59e0b" opacity="0.85" />
              <text x="10" y="17" fontSize="8" fill="white" fontWeight="bold">A</text>
            </svg>
            <span className="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full bg-emerald-400 ring-2 ring-[#080c12]">
              <span className="absolute inset-0 rounded-full bg-emerald-400 animate-ping opacity-75" />
            </span>
          </div>
          <span className="font-mono font-bold tracking-[0.15em] text-white text-sm">AEGISOPS</span>
          <span className="hidden sm:block text-white/10">|</span>
          <span className="hidden sm:block font-mono text-[11px] text-slate-500">
            {activeRunId ? `run:${activeRunId.slice(0, 8)}…` : "awaiting incident"}
          </span>
          {runDetail && <StatusBadge status={runDetail.status} />}
          <span className={clsx(
            "px-2 py-0.5 rounded text-[10px] font-mono font-bold border",
            isLive
              ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
              : "bg-slate-800 border-slate-700 text-slate-400"
          )}>
            {isLive ? "● LIVE" : "○ REPLAY"}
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
              {!isLive && (runDetail?.usd ?? 0) === 0 && <strong className="ml-1 text-slate-400">SELF-HOSTED</strong>}
            </span>
            <span>TIME <strong className="text-slate-200 ml-1">{elapsed}s</strong></span>
          </div>

          <motion.button
            whileHover={{ scale: 1.03 }}
            whileTap={{ scale: 0.97 }}
            onClick={triggerKill}
            disabled={!activeRunId || isKilled}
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
                className="col-span-2 px-3 py-2 rounded-lg bg-amber-500/10 hover:bg-amber-500/20 border border-amber-500/30 text-amber-300 font-mono text-xs flex items-center justify-center gap-2 transition"
              >
                <Play className="w-3.5 h-3.5" />
                S1 — NoneType AttributeError
              </motion.button>
              <motion.button
                whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                onClick={() => triggerScenario("s3")}
                className="px-2 py-1.5 rounded-lg bg-red-500/10 hover:bg-red-500/20 border border-red-500/30 text-red-300 font-mono text-xs flex items-center gap-1.5 transition"
              >
                <ShieldAlert className="w-3 h-3" /> S3 Hostile
              </motion.button>
              <motion.button
                whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                onClick={() => triggerScenario("s5")}
                className="px-2 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-slate-400 font-mono text-xs transition"
              >
                S5 Unfixable
              </motion.button>
              <motion.button
                whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}
                onClick={triggerCI}
                className="col-span-2 px-3 py-2 rounded-lg bg-sky-500/10 hover:bg-sky-500/20 border border-sky-500/30 text-sky-300 font-mono text-xs flex items-center justify-center gap-2 transition"
              >
                <GitBranch className="w-3.5 h-3.5" />
                Simulated CI event (EXPERIMENTAL)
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
                  placeholder="scenarios/demo_site (public repos disabled)"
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
              <div className="text-[9px] text-amber-300/80">
                Public GitHub repos are disabled until isolated execution is implemented.
              </div>
              {/* Setup Stages */}
              <div className="grid grid-cols-2 gap-1 text-center text-[9px] min-[1100px]:grid-cols-4">
                {["CLONING", "BUILDING", "STARTING", "WATCHING"].map((st) => (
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
              {appStatus?.app_url && (
                <div className="flex items-center justify-between text-sky-400">
                  <a href={appStatus.app_url} target="_blank" rel="noreferrer" className="underline">
                    Open Demo App ({appStatus.app_url})
                  </a>
                  {appStatus.last_sha && <span className="text-slate-500">sha:{appStatus.last_sha}</span>}
                </div>
              )}
              {appStatus?.stage === "WATCHING" && (
                <div className="grid grid-cols-3 gap-1 pt-1">
                  <button onClick={() => handleTriggerBug(1)} className="py-1 rounded bg-red-500/15 hover:bg-red-500/25 border border-red-500/30 text-red-300">
                    Bug 1 (500)
                  </button>
                  <button onClick={() => handleTriggerBug(2)} className="py-1 rounded bg-red-500/15 hover:bg-red-500/25 border border-red-500/30 text-red-300">
                    Bug 2 (500)
                  </button>
                  <button onClick={() => handleTriggerBug(3)} className="py-1 rounded bg-red-500/15 hover:bg-red-500/25 border border-red-500/30 text-red-300">
                    Bug 3 (500)
                  </button>
                </div>
              )}
              {appStatus?.error && <div className="text-red-400 break-words">{appStatus.error}</div>}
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
                {diffEvents.length === 0 ? (
                  <div className="py-20 text-center">
                    <FileDiff className="w-10 h-10 mx-auto mb-3 text-slate-700" />
                    <p className="font-mono text-xs text-slate-600">No code patches recorded yet.</p>
                  </div>
                ) : (
                  diffEvents.map((ev) => (
                    <div key={ev.seq}>
                      <div className="flex items-center gap-2 mb-2">
                        <span className="font-mono text-[11px] text-slate-500">#{ev.seq}</span>
                        <span className="font-mono text-xs text-slate-300">{ev.data.file}</span>
                      </div>
                      <DiffViewer diff={ev.data.diff ?? ""} />
                    </div>
                  ))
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
                      <StatusBadge status={runDetail.stop_reason ?? runDetail.status} />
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
                ["Mode",    isLive ? "LIVE" : "REPLAY",   isLive ? "text-emerald-400" : "text-slate-400"],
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
                          <select
                            value={cfgMode}
                            onChange={(e) => setCfgMode(e.target.value)}
                            className="bg-black/50 border border-white/10 rounded px-1.5 py-1 text-slate-200"
                          >
                            <option value="LIVE">MODE: LIVE</option>
                            <option value="REPLAY">MODE: REPLAY</option>
                          </select>
                        </div>

                        <input
                          type="password"
                          value={adminToken}
                          onChange={(e) => handleAdminTokenChange(e.target.value)}
                          placeholder="Admin Token (X-Admin-Token)"
                          className="w-full bg-black/50 border border-white/10 rounded px-2 py-1 text-slate-200 placeholder:text-slate-600"
                        />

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
                          Suggestions are not availability guarantees. Fetch checks model IDs on the selected provider endpoint.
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
