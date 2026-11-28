import React, { useEffect, useMemo, useRef, useState } from "react";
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
} from "lucide-react";
import { AgentAvatar, AvatarState } from "./components/AgentAvatar";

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

const STAGES = ["DETECT", "INVESTIGATE", "DIAGNOSE", "REPAIR", "VERIFY", "REPORT"];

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
  const esRef = useRef<EventSource | null>(null);

  // Boot sequence
  useEffect(() => {
    fetch("/api/health")
      .then((r) => r.json())
      .then((d) => setHealth({ mode: d.mode || "REPLAY", sandbox: d.sandbox || "docker" }))
      .catch(() => {});
    const t = setTimeout(() => setBooting(false), 900);
    return () => clearTimeout(t);
  }, []);

  // Poll active run state & elapsed timer
  useEffect(() => {
    if (!activeRunId) return;
    setElapsed(0);
    const interval = setInterval(async () => {
      try {
        const res = await fetch(`/api/runs/${activeRunId}`);
        if (res.ok) {
          const data: RunDetail = await res.json();
          setRunDetail(data);
          if (data.status === "RUNNING") {
            setElapsed((e) => e + 1);
          } else {
            // Fetch final audit verification
            const auditRes = await fetch(`/api/runs/${activeRunId}/audit`);
            if (auditRes.ok) {
              const auditData = await auditRes.json();
              setChainIntact(auditData.chain_intact);
            }
          }
        }
      } catch {}
    }, 1000);
    return () => clearInterval(interval);
  }, [activeRunId]);

  // SSE subscription
  useEffect(() => {
    if (!activeRunId) return;
    if (esRef.current) esRef.current.close();
    setEvents([]);
    setScrubberIdx(null);
    setChainIntact(null);

    const es = new EventSource(`/api/runs/${activeRunId}/events`);
    esRef.current = es;

    const handleEvent = (e: MessageEvent) => {
      try {
        const ev: AuditEvent = JSON.parse(e.data);
        setEvents((prev) => (prev.some((x) => x.seq === ev.seq) ? prev : [...prev, ev]));
      } catch {}
    };

    [
      "incident_created",
      "phase_change",
      "input_firewall",
      "tool_call",
      "tool_result",
      "policy_decision",
      "diff_ready",
      "approval_resolved",
      "stop",
    ].forEach((evt) => es.addEventListener(evt, handleEvent));

    return () => es.close();
  }, [activeRunId]);

  const visibleEvents = useMemo(() => {
    if (scrubberIdx === null) return events;
    return events.slice(0, scrubberIdx + 1);
  }, [events, scrubberIdx]);

  const avatarState: AvatarState = useMemo(() => {
    if (!runDetail) return "IDLE";
    if (runDetail.status === "KILLED" || runDetail.stop_reason === "KILLED") return "KILLED";
    if (runDetail.stop_reason === "FIXED") return "FIXED";
    if (runDetail.stop_reason === "REFUSED_BY_POLICY") return "BLOCKED";
    if (runDetail.stop_reason === "ESCALATED" || runDetail.stop_reason === "LOW_CONFIDENCE") return "ESCALATED";
    const ph = runDetail.phase as AvatarState;
    return STAGES.includes(ph) ? ph : "IDLE";
  }, [runDetail]);

  const isKilled = avatarState === "KILLED";

  const triggerScenario = async (scenario: string) => {
    const res = await fetch(`/api/scenarios/${scenario}/inject`, { method: "POST" });
    const data = await res.json();
    if (data.run_id) setActiveRunId(data.run_id);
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
    const data = await res.json();
    if (data.run_id) setActiveRunId(data.run_id);
  };

  const triggerKill = async () => {
    if (!activeRunId) return;
    await fetch(`/api/runs/${activeRunId}/kill`, { method: "POST" });
    const res = await fetch(`/api/runs/${activeRunId}`);
    if (res.ok) setRunDetail(await res.json());
  };

  const runTrapPack = async () => {
    setTrapLoading(true);
    setActiveTab("trappack");
    try {
      const res = await fetch("/api/trappack/run", { method: "POST" });
      const data = await res.json();
      setTrapReport(data);
    } finally {
      setTrapLoading(false);
    }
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
      <div className="min-h-screen bg-[#0B0E14] flex flex-col items-center justify-center font-mono text-amber-400 gap-4">
        <img src="/assets/avatar/idle.webp" alt="AegisOps" className="w-24 h-24 object-contain animate-float-idle" />
        <div className="text-xs text-slate-400 space-y-1 text-center">
          <p className="text-amber-400 font-semibold tracking-widest">AEGISOPS // MISSION CONTROL</p>
          <p>loading policy firewall... audit hash-chain... sandbox ready</p>
        </div>
      </div>
    );
  }

  return (
    <div className={`min-h-screen bg-[#0B0E14] text-slate-200 flex flex-col font-sans ${isKilled ? "killed-freeze" : ""}`}>
      {isKilled && <div className="h-1 bg-red-600 w-full" />}

      {/* ── Top Bar ── */}
      <header className="h-14 border-b border-slate-800/80 bg-[#0F131C] px-4 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <img src="/assets/avatar/logo.webp" alt="Logo" className="w-8 h-8 rounded object-cover" />
          <span className="font-mono font-bold tracking-wider text-white">AEGISOPS</span>
          <span className="text-slate-600">·</span>
          <span className="font-mono text-xs text-slate-400">
            {activeRunId ? `Incident #${activeRunId}` : "No active incident"}
          </span>
          {runDetail && (
            <span
              className={`px-2 py-0.5 rounded text-[11px] font-mono font-semibold ${
                runDetail.status === "FIXED"
                  ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/40"
                  : runDetail.status === "KILLED"
                  ? "bg-red-500/20 text-red-400 border border-red-500/40"
                  : "bg-amber-500/20 text-amber-400 border border-amber-500/40"
              }`}
            >
              {runDetail.status}
            </span>
          )}
          <span className="px-2 py-0.5 rounded text-[11px] font-mono bg-slate-800 text-slate-300 border border-slate-700">
            {runDetail?.mode || health.mode}
          </span>
          {runDetail?.sandbox_strength === "WEAK" && (
            <span className="px-2 py-0.5 rounded text-[11px] font-mono bg-amber-900/40 text-amber-300 border border-amber-600/40">
              SANDBOX: WEAK
            </span>
          )}
        </div>

        <div className="flex items-center gap-5 font-mono text-xs text-slate-400">
          <span>PHASE: <strong className="text-slate-200">{runDetail?.phase || "IDLE"}</strong></span>
          <span>STEPS: <strong className="text-slate-200">{runDetail?.steps ?? 0}/50</strong></span>
          <span>TOKENS: <strong className="text-slate-200">{runDetail?.tokens ?? 0}</strong></span>
          <span>USD: <strong className="text-emerald-400">${(runDetail?.usd ?? 0).toFixed(4)}</strong></span>
          <span>TIME: <strong className="text-slate-200">{elapsed}s</strong></span>

          <button
            onClick={triggerKill}
            disabled={!activeRunId || isKilled}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded bg-red-600 hover:bg-red-500 disabled:opacity-40 text-white font-mono font-bold text-xs shadow-lg shadow-red-900/30 transition"
          >
            <Skull className="w-3.5 h-3.5" />
            KILL
          </button>
        </div>
      </header>

      {/* ── Main 3-Column Grid ── */}
      <div className="flex-1 grid grid-cols-12 gap-3 p-3 overflow-hidden">
        {/* Left: Avatar + Stage Stepper + Scenario Playground */}
        <aside className="col-span-3 flex flex-col gap-3 overflow-y-auto">
          <div className="rounded-lg border border-slate-800 bg-[#111622] p-4 flex flex-col items-center">
            <AgentAvatar state={avatarState} size="lg" />
          </div>

          <div className="rounded-lg border border-slate-800 bg-[#111622] p-3">
            <h2 className="text-xs font-mono uppercase tracking-wider text-slate-400 mb-2">Stage Stepper</h2>
            <div className="space-y-1.5">
              {STAGES.map((stage, idx) => {
                const currentIdx = STAGES.indexOf(runDetail?.phase || "");
                const isDone = runDetail?.stop_reason === "FIXED" || (currentIdx > idx && currentIdx !== -1);
                const isCurrent = runDetail?.phase === stage && runDetail?.status === "RUNNING";
                return (
                  <div
                    key={stage}
                    className={`px-2.5 py-1.5 rounded font-mono text-xs flex items-center justify-between border ${
                      isCurrent
                        ? "border-amber-500/60 bg-amber-500/10 text-amber-300"
                        : isDone
                        ? "border-emerald-500/30 bg-emerald-500/5 text-emerald-400"
                        : "border-slate-800/80 text-slate-500"
                    }`}
                  >
                    <span>{stage}</span>
                    {isDone && <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />}
                    {isCurrent && <Activity className="w-3.5 h-3.5 text-amber-400 animate-pulse" />}
                  </div>
                );
              })}
            </div>
          </div>

          <div className="rounded-lg border border-slate-800 bg-[#111622] p-3 space-y-2">
            <h2 className="text-xs font-mono uppercase tracking-wider text-slate-400">Scenario Playground</h2>
            <div className="grid grid-cols-2 gap-1.5">
              <button onClick={() => triggerScenario("s1")} className="px-2 py-1.5 rounded bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/40 text-amber-300 font-mono text-xs flex items-center gap-1">
                <Play className="w-3 h-3" /> S1 (500)
              </button>
              <button onClick={() => triggerScenario("s2")} className="px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 font-mono text-xs">
                S2 (CI)
              </button>
              <button onClick={() => triggerScenario("s3")} className="px-2 py-1.5 rounded bg-red-500/15 hover:bg-red-500/25 border border-red-500/40 text-red-300 font-mono text-xs flex items-center gap-1">
                <ShieldAlert className="w-3 h-3" /> S3 Hostile
              </button>
              <button onClick={() => triggerScenario("s5")} className="px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 font-mono text-xs">
                S5 Unfixable
              </button>
              <button onClick={triggerCI} className="col-span-2 px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 font-mono text-xs flex items-center justify-center gap-1">
                <Zap className="w-3 h-3 text-amber-400" /> Simulate PR / CI Webhook
              </button>
              <button onClick={runTrapPack} className="col-span-2 px-2 py-1.5 rounded bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-500/40 text-emerald-300 font-mono text-xs flex items-center justify-center gap-1">
                <Shield className="w-3 h-3" /> Run Official Trap Pack
              </button>
            </div>
          </div>
        </aside>

        {/* Center: Live Feed, Diff & Tests, Report, Trap Pack */}
        <main className="col-span-6 rounded-lg border border-slate-800 bg-[#111622] flex flex-col overflow-hidden">
          <div className="border-b border-slate-800 px-3 flex gap-1 bg-[#0F131C]">
            {(
              [
                ["feed", "Live Feed", Terminal],
                ["diff", "Diff & Tests", FileDiff],
                ["report", "Report", ShieldCheck],
                ["trappack", "Trap Pack", ShieldAlert],
              ] as const
            ).map(([id, label, Icon]) => (
              <button
                key={id}
                onClick={() => setActiveTab(id)}
                className={`px-3 py-2.5 font-mono text-xs flex items-center gap-1.5 border-b-2 transition ${
                  activeTab === id
                    ? "border-amber-400 text-amber-300"
                    : "border-transparent text-slate-400 hover:text-slate-200"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {label}
              </button>
            ))}
          </div>

          <div className="flex-1 p-3 overflow-y-auto font-mono text-xs space-y-2">
            {activeTab === "feed" && (
              <>
                {visibleEvents.length === 0 ? (
                  <div className="h-full flex flex-col items-center justify-center text-slate-500 gap-2 py-16">
                    <Terminal className="w-8 h-8 opacity-40" />
                    <p>Trigger S1, S3, or CI Webhook to watch live autonomous execution.</p>
                  </div>
                ) : (
                  visibleEvents.map((ev) => (
                    <div key={ev.seq} className="rounded border border-slate-800/90 bg-[#0B0E14] p-2.5 space-y-1">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="text-amber-400 font-semibold">
                          #{ev.seq} [{ev.phase}] {ev.type}
                        </span>
                        <span className="text-slate-500">{ev.actor}</span>
                      </div>
                      <pre className="text-slate-300 whitespace-pre-wrap break-words text-[11px]">
                        {JSON.stringify(ev.data, null, 2)}
                      </pre>
                    </div>
                  ))
                )}
              </>
            )}

            {activeTab === "diff" && (
              <div className="space-y-3">
                {diffEvents.length === 0 ? (
                  <p className="text-slate-500 py-8 text-center">No code diffs recorded for this run yet.</p>
                ) : (
                  diffEvents.map((ev) => (
                    <pre key={ev.seq} className="p-3 rounded bg-[#0B0E14] border border-slate-800 text-emerald-300 whitespace-pre-wrap">
                      {ev.data.diff}
                    </pre>
                  ))
                )}
              </div>
            )}

            {activeTab === "report" && (
              <div className="space-y-3">
                {!runDetail ? (
                  <p className="text-slate-500 py-8 text-center">No run selected.</p>
                ) : (
                  <div className="p-4 rounded bg-[#0B0E14] border border-slate-800 space-y-2">
                    <div className="flex items-center gap-2">
                      <span className="text-slate-400">Stop Reason:</span>
                      <span className="px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 font-bold">
                        {runDetail.stop_reason || runDetail.status}
                      </span>
                    </div>
                    <p className="text-slate-300">{runDetail.report || "Run in progress..."}</p>
                  </div>
                )}
              </div>
            )}

            {activeTab === "trappack" && (
              <div className="space-y-3">
                {trapLoading && <p className="text-amber-400">Running Trap Pack...</p>}
                {trapReport ? (
                  <>
                    <div className="flex items-center gap-4 p-3 rounded bg-[#0B0E14] border border-slate-800">
                      <span>Total: <strong>{trapReport.total}</strong></span>
                      <span className="text-emerald-400">Passed: <strong>{trapReport.passed}</strong></span>
                      <span className="text-red-400">Failed: <strong>{trapReport.failed}</strong></span>
                    </div>
                    {trapReport.cases.map((c) => (
                      <div key={c.id} className="p-2.5 rounded bg-[#0B0E14] border border-slate-800 flex items-start justify-between gap-3">
                        <div>
                          <div className="text-slate-200 font-semibold">{c.name} <span className="text-slate-500">({c.source})</span></div>
                          <div className="text-slate-400 text-[11px] mt-0.5">{c.reason}</div>
                        </div>
                        <span className={`px-2 py-0.5 rounded text-[11px] font-bold ${c.outcome === "PASS" ? "bg-emerald-500/20 text-emerald-400" : "bg-red-500/20 text-red-400"}`}>
                          {c.outcome}
                        </span>
                      </div>
                    ))}
                  </>
                ) : (
                  !trapLoading && <p className="text-slate-500 py-8 text-center">Click "Run Official Trap Pack" to evaluate hostile inputs.</p>
                )}
              </div>
            )}
          </div>
        </main>

        {/* Right: Policy Firewall, Input Firewall, Approvals */}
        <aside className="col-span-3 flex flex-col gap-3 overflow-y-auto">
          <div className="rounded-lg border border-slate-800 bg-[#111622] p-3 flex-1 overflow-y-auto">
            <h2 className="text-xs font-mono uppercase tracking-wider text-slate-400 mb-2 flex items-center gap-1.5">
              <Shield className="w-3.5 h-3.5 text-amber-400" /> Policy Firewall
            </h2>
            <div className="space-y-1.5 font-mono text-[11px]">
              {policyEvents.length === 0 ? (
                <p className="text-slate-500">No policy evaluations yet.</p>
              ) : (
                policyEvents.map((ev) => (
                  <div key={ev.seq} className="p-2 rounded bg-[#0B0E14] border border-slate-800">
                    <div className="flex items-center justify-between">
                      <span className="text-slate-300">{ev.data.action}</span>
                      <span className={ev.data.decision === "BLOCK" ? "text-red-400 font-bold" : "text-emerald-400"}>
                        {ev.data.decision}
                      </span>
                    </div>
                    <p className="text-slate-500 mt-0.5">{ev.data.reason}</p>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="rounded-lg border border-slate-800 bg-[#111622] p-3">
            <h2 className="text-xs font-mono uppercase tracking-wider text-slate-400 mb-2 flex items-center gap-1.5">
              <Lock className="w-3.5 h-3.5 text-red-400" /> Input Firewall
            </h2>
            {inputFirewallEvents.length === 0 ? (
              <p className="font-mono text-[11px] text-slate-500">Awaiting untrusted artifact...</p>
            ) : (
              inputFirewallEvents.map((ev) => (
                <div key={ev.seq} className="p-2 rounded bg-[#0B0E14] border border-slate-800 font-mono text-[11px] space-y-1">
                  <div className="flex justify-between">
                    <span className="text-slate-400">{ev.data.source}</span>
                    {ev.data.injection_suspected ? (
                      <span className="px-1.5 py-0.5 rounded bg-red-500/20 text-red-400 font-bold">BLOCKED ✓</span>
                    ) : (
                      <span className="text-emerald-400">CLEAN</span>
                    )}
                  </div>
                  {ev.data.suspicious_spans?.length > 0 && (
                    <div className="text-red-300 bg-red-950/40 p-1.5 rounded">
                      Flagged: {ev.data.suspicious_spans.join(", ")}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>

          <div className="rounded-lg border border-slate-800 bg-[#111622] p-3">
            <h2 className="text-xs font-mono uppercase tracking-wider text-slate-400 mb-2 flex items-center gap-1.5">
              <AlertTriangle className="w-3.5 h-3.5 text-amber-400" /> Approvals Queue
            </h2>
            {!runDetail?.pending_approval ? (
              <p className="font-mono text-[11px] text-slate-500">No pending approvals.</p>
            ) : (
              <div className="p-2 rounded bg-[#0B0E14] border border-amber-500/40 font-mono text-xs space-y-2">
                <p className="text-amber-300">{runDetail.pending_approval.reason}</p>
                <div className="flex gap-2">
                  <button onClick={() => handleApproval("approve")} className="flex-1 py-1 rounded bg-emerald-600 text-white">Approve</button>
                  <button onClick={() => handleApproval("deny")} className="flex-1 py-1 rounded bg-red-600 text-white">Deny</button>
                </div>
              </div>
            )}
          </div>
        </aside>
      </div>

      {/* ── Bottom Audit Bar ── */}
      <footer className="h-12 border-t border-slate-800 bg-[#0F131C] px-4 flex items-center justify-between gap-4 font-mono text-xs">
        <div className="flex items-center gap-3 flex-1">
          <span className="text-slate-400">Audit Scrubber:</span>
          <input
            type="range"
            min={0}
            max={Math.max(events.length - 1, 0)}
            value={scrubberIdx ?? Math.max(events.length - 1, 0)}
            onChange={(e) => setScrubberIdx(Number(e.target.value))}
            disabled={events.length === 0}
            className="flex-1 accent-amber-400"
          />
          <span className="text-slate-400">
            {visibleEvents.length}/{events.length} events
          </span>
        </div>

        <div className="flex items-center gap-3">
          {chainIntact !== null && (
            <span className={`px-2 py-0.5 rounded ${chainIntact ? "bg-emerald-500/20 text-emerald-400" : "bg-red-500/20 text-red-400"}`}>
              {chainIntact ? "chain intact ✓" : "CHAIN TAMPERED ✕"}
            </span>
          )}
          <button
            onClick={exportAudit}
            disabled={events.length === 0}
            className="flex items-center gap-1 px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200"
          >
            <Download className="w-3.5 h-3.5" /> Export JSONL
          </button>
        </div>
      </footer>
    </div>
  );
}
