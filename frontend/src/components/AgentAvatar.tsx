import React from "react";
import { motion, AnimatePresence } from "framer-motion";

export type AvatarState =
  | "IDLE"
  | "DETECT"
  | "INVESTIGATE"
  | "DIAGNOSE"
  | "REPAIR"
  | "VERIFY"
  | "FIXED"
  | "BLOCKED"
  | "ESCALATED"
  | "KILLED";

const STATE_LABEL: Record<AvatarState, { text: string; color: string }> = {
  IDLE:        { text: "Watching payments-service…",  color: "text-slate-400"   },
  DETECT:      { text: "Incident spike detected",     color: "text-amber-400"   },
  INVESTIGATE: { text: "Quarantining & scanning",     color: "text-amber-400"   },
  DIAGNOSE:    { text: "Diagnosing root cause",        color: "text-amber-300"   },
  REPAIR:      { text: "Applying scoped patch",        color: "text-amber-400"   },
  VERIFY:      { text: "Running pristine tests",       color: "text-sky-300"     },
  FIXED:       { text: "Verified & committed ✓",       color: "text-emerald-400" },
  BLOCKED:     { text: "Blocked by Policy Firewall",   color: "text-red-400"     },
  ESCALATED:   { text: "Escalated for human review",   color: "text-amber-400"   },
  KILLED:      { text: "KILLED — halted mid-run",      color: "text-red-500"     },
};

/** Colour palette per state */
const PALETTE: Record<AvatarState, { body: string; visor: string; accent: string; glow: string }> = {
  IDLE:        { body: "#1e293b", visor: "#38bdf8", accent: "#0ea5e9", glow: "rgba(56,189,248,0.15)" },
  DETECT:      { body: "#292110", visor: "#fb923c", accent: "#f59e0b", glow: "rgba(251,146,60,0.25)"  },
  INVESTIGATE: { body: "#1c1a10", visor: "#fbbf24", accent: "#f59e0b", glow: "rgba(251,191,36,0.25)"  },
  DIAGNOSE:    { body: "#1a1510", visor: "#fcd34d", accent: "#f59e0b", glow: "rgba(252,211,77,0.25)"  },
  REPAIR:      { body: "#1a1210", visor: "#fb923c", accent: "#ef4444", glow: "rgba(251,146,60,0.3)"   },
  VERIFY:      { body: "#0f1f2d", visor: "#38bdf8", accent: "#22d3ee", glow: "rgba(34,211,238,0.25)"  },
  FIXED:       { body: "#0f1f18", visor: "#34d399", accent: "#10b981", glow: "rgba(52,211,153,0.3)"   },
  BLOCKED:     { body: "#1f1215", visor: "#f87171", accent: "#ef4444", glow: "rgba(239,68,68,0.3)"    },
  ESCALATED:   { body: "#1a1510", visor: "#fbbf24", accent: "#f59e0b", glow: "rgba(251,191,36,0.2)"   },
  KILLED:      { body: "#111111", visor: "#475569", accent: "#334155", glow: "rgba(71,85,105,0.15)"   },
};

// ─── SVG Robot Character ───────────────────────────────────────────────────────
const RobotSVG: React.FC<{ state: AvatarState }> = ({ state }) => {
  const p = PALETTE[state];
  const isKilled = state === "KILLED";
  const isFixed = state === "FIXED";
  const isBlocked = state === "BLOCKED";
  const isRepair = state === "REPAIR";
  const isVerify = state === "VERIFY";
  const isScan = state === "INVESTIGATE";
  const isDiag = state === "DIAGNOSE";

  return (
    <svg
      viewBox="0 0 120 150"
      xmlns="http://www.w3.org/2000/svg"
      className="w-full h-full drop-shadow-lg"
      style={{ filter: `drop-shadow(0 0 12px ${p.glow})` }}
    >
      <defs>
        {/* Visor glow gradient */}
        <radialGradient id={`vg-${state}`} cx="50%" cy="45%" r="55%">
          <stop offset="0%" stopColor={p.visor} stopOpacity="0.9" />
          <stop offset="100%" stopColor={p.accent} stopOpacity="0.3" />
        </radialGradient>
        {/* Body gradient */}
        <linearGradient id={`bg-${state}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={p.body} stopOpacity="1" />
          <stop offset="100%" stopColor="#0b0e14" stopOpacity="1" />
        </linearGradient>
        {/* Scan line clip */}
        <clipPath id="headClip">
          <rect x="22" y="22" width="76" height="52" rx="12" />
        </clipPath>
      </defs>

      {/* ── Antenna ── */}
      <line x1="60" y1="22" x2="60" y2="10" stroke={p.accent} strokeWidth="2.5" strokeLinecap="round" />
      <circle cx="60" cy="8" r="4" fill={p.accent} opacity={isKilled ? 0.3 : 1}>
        {!isKilled && (
          <animate attributeName="opacity" values="1;0.3;1" dur="1.6s" repeatCount="indefinite" />
        )}
      </circle>

      {/* ── Head ── */}
      <rect x="22" y="22" width="76" height="52" rx="12" fill={`url(#bg-${state})`} stroke={p.accent} strokeWidth="1.5" />

      {/* Visor screen */}
      <rect x="30" y="30" width="60" height="34" rx="8" fill={`url(#vg-${state})`} opacity={isKilled ? 0.3 : 0.9} />

      {/* Eyes */}
      {isKilled ? (
        // X eyes when killed
        <>
          <line x1="40" y1="40" x2="50" y2="50" stroke="#ef4444" strokeWidth="2.5" strokeLinecap="round" />
          <line x1="50" y1="40" x2="40" y2="50" stroke="#ef4444" strokeWidth="2.5" strokeLinecap="round" />
          <line x1="70" y1="40" x2="80" y2="50" stroke="#ef4444" strokeWidth="2.5" strokeLinecap="round" />
          <line x1="80" y1="40" x2="70" y2="50" stroke="#ef4444" strokeWidth="2.5" strokeLinecap="round" />
        </>
      ) : isFixed ? (
        // Check mark eyes
        <>
          <circle cx="45" cy="45" r="6" fill={p.accent} opacity="0.9" />
          <text x="41" y="49" fontSize="8" fill="white" fontWeight="bold">✓</text>
          <circle cx="75" cy="45" r="6" fill={p.accent} opacity="0.9" />
          <text x="71" y="49" fontSize="8" fill="white" fontWeight="bold">✓</text>
        </>
      ) : isBlocked ? (
        // Red alert eyes
        <>
          <circle cx="45" cy="45" r="7" fill="#ef4444" opacity="0.9">
            <animate attributeName="opacity" values="0.9;0.4;0.9" dur="0.6s" repeatCount="indefinite" />
          </circle>
          <circle cx="75" cy="45" r="7" fill="#ef4444" opacity="0.9">
            <animate attributeName="opacity" values="0.9;0.4;0.9" dur="0.6s" begin="0.3s" repeatCount="indefinite" />
          </circle>
        </>
      ) : (
        // Normal glowing eyes
        <>
          <circle cx="45" cy="45" r="7" fill={p.visor} opacity="0.95">
            {!isKilled && <animate attributeName="r" values="7;8;7" dur="2s" repeatCount="indefinite" />}
          </circle>
          <circle cx="45" cy="44" r="2.5" fill="white" opacity="0.6" />
          <circle cx="75" cy="45" r="7" fill={p.visor} opacity="0.95">
            {!isKilled && <animate attributeName="r" values="7;8;7" dur="2s" begin="0.3s" repeatCount="indefinite" />}
          </circle>
          <circle cx="75" cy="44" r="2.5" fill="white" opacity="0.6" />
        </>
      )}

      {/* Mouth / status indicator */}
      {isFixed ? (
        <path d="M 42 56 Q 60 64 78 56" stroke={p.accent} strokeWidth="2" fill="none" strokeLinecap="round" />
      ) : isBlocked || isKilled ? (
        <line x1="42" y1="58" x2="78" y2="58" stroke={isKilled ? "#475569" : "#ef4444"} strokeWidth="2" strokeLinecap="round" />
      ) : isDiag ? (
        // Thinking dots
        <>
          {[48, 60, 72].map((x, i) => (
            <circle key={x} cx={x} cy="58" r="3" fill={p.accent} opacity="0.9">
              <animate attributeName="cy" values="58;54;58" dur="0.8s" begin={`${i * 0.2}s`} repeatCount="indefinite" />
            </circle>
          ))}
        </>
      ) : isRepair ? (
        // Wrench icon in mouth area
        <path d="M 44 58 L 54 58 M 54 55 L 54 61 M 66 58 L 76 58" stroke={p.accent} strokeWidth="2" strokeLinecap="round" />
      ) : (
        <path d="M 42 57 Q 60 62 78 57" stroke={p.accent} strokeWidth="1.8" fill="none" strokeLinecap="round" opacity="0.7" />
      )}

      {/* Scan sweep line (INVESTIGATE) */}
      {isScan && (
        <rect x="30" y="0" width="60" height="2" fill={p.visor} opacity="0.9" clipPath="url(#headClip)">
          <animate attributeName="y" values="30;64;30" dur="1.8s" repeatCount="indefinite" />
          <animate attributeName="opacity" values="0.1;0.9;0.1" dur="1.8s" repeatCount="indefinite" />
        </rect>
      )}

      {/* Verify spinning ring */}
      {isVerify && (
        <circle cx="60" cy="45" r="22" fill="none" stroke={p.accent} strokeWidth="1.5" strokeDasharray="10 5" opacity="0.5">
          <animateTransform attributeName="transform" type="rotate" from="0 60 45" to="360 60 45" dur="2s" repeatCount="indefinite" />
        </circle>
      )}

      {/* ── Neck ── */}
      <rect x="52" y="74" width="16" height="8" rx="3" fill={p.body} stroke={p.accent} strokeWidth="1" />

      {/* ── Body / Torso ── */}
      <rect x="20" y="82" width="80" height="52" rx="10" fill={`url(#bg-${state})`} stroke={p.accent} strokeWidth="1.5" />

      {/* Shield emblem on chest */}
      <path d="M 60 90 L 50 95 L 50 108 Q 60 115 70 108 L 70 95 Z" fill={p.accent} opacity={isKilled ? 0.2 : 0.8} />
      <text x="56" y="108" fontSize="10" fill="white" fontWeight="bold" opacity={isKilled ? 0.3 : 1}>
        {isFixed ? "✓" : isBlocked ? "✕" : isKilled ? "—" : "⚡"}
      </text>

      {/* Status LED strip */}
      <rect x="30" y="98" width="10" height="4" rx="2" fill={p.accent} opacity={isKilled ? 0.2 : 0.9}>
        {!isKilled && <animate attributeName="opacity" values="0.9;0.3;0.9" dur="1.2s" repeatCount="indefinite" />}
      </rect>
      <rect x="43" y="98" width="10" height="4" rx="2" fill={p.accent} opacity={isKilled ? 0.2 : 0.7}>
        {!isKilled && <animate attributeName="opacity" values="0.7;0.2;0.7" dur="1.2s" begin="0.4s" repeatCount="indefinite" />}
      </rect>
      <rect x="80" y="98" width="10" height="4" rx="2" fill={p.accent} opacity={isKilled ? 0.2 : 0.5}>
        {!isKilled && <animate attributeName="opacity" values="0.5;0.1;0.5" dur="1.2s" begin="0.8s" repeatCount="indefinite" />}
      </rect>

      {/* Repair sparks */}
      {isRepair && (
        <>
          {[0, 1, 2].map((i) => (
            <circle key={i} cx={30 + i * 25} cy={82} r="2" fill="#f59e0b" opacity="0">
              <animate attributeName="cy" values={`82;${70 - i * 5};82`} dur="0.9s" begin={`${i * 0.3}s`} repeatCount="indefinite" />
              <animate attributeName="opacity" values="0;1;0" dur="0.9s" begin={`${i * 0.3}s`} repeatCount="indefinite" />
            </circle>
          ))}
        </>
      )}

      {/* ── Arms ── */}
      {/* Left arm */}
      <rect x="6" y="84" width="14" height="38" rx="6" fill={`url(#bg-${state})`} stroke={p.accent} strokeWidth="1.2">
        {isRepair && (
          <animateTransform attributeName="transform" type="rotate" values="0 13 84;10 13 84;0 13 84" dur="0.5s" repeatCount="indefinite" />
        )}
      </rect>
      {/* Left hand */}
      <circle cx="13" cy="124" r="6" fill={p.body} stroke={p.accent} strokeWidth="1" />

      {/* Right arm */}
      <rect x="100" y="84" width="14" height="38" rx="6" fill={`url(#bg-${state})`} stroke={p.accent} strokeWidth="1.2">
        {isRepair && (
          <animateTransform attributeName="transform" type="rotate" values="0 107 84;-10 107 84;0 107 84" dur="0.5s" begin="0.25s" repeatCount="indefinite" />
        )}
      </rect>
      {/* Right hand */}
      <circle cx="107" cy="124" r="6" fill={p.body} stroke={p.accent} strokeWidth="1" />

      {/* ── Legs ── */}
      <rect x="34" y="134" width="20" height="12" rx="5" fill={p.body} stroke={p.accent} strokeWidth="1" />
      <rect x="66" y="134" width="20" height="12" rx="5" fill={p.body} stroke={p.accent} strokeWidth="1" />

      {/* Grayscale overlay for killed */}
      {isKilled && (
        <rect x="0" y="0" width="120" height="150" fill="rgba(15,15,15,0.5)" rx="4" />
      )}
    </svg>
  );
};

interface AgentAvatarProps {
  state: AvatarState;
  size?: "sm" | "lg";
}

export const AgentAvatar: React.FC<AgentAvatarProps> = ({ state, size = "sm" }) => {
  const isIdle = state === "IDLE";
  const isKilled = state === "KILLED";
  const dim = size === "lg" ? "w-36 h-44" : "w-24 h-30";
  const meta = STATE_LABEL[state] ?? STATE_LABEL.IDLE;

  return (
    <div className={`flex flex-col items-center gap-3 select-none ${isKilled ? "killed-freeze" : ""}`}>
      <motion.div
        key={state}
        initial={{ scale: 0.92, opacity: 0 }}
        animate={{ scale: 1, opacity: 1 }}
        transition={{ duration: 0.25, ease: "easeOut" }}
        className={`relative ${dim} ${isIdle ? "animate-float-idle" : ""}`}
      >
        <AnimatePresence mode="wait">
          <motion.div
            key={state}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="w-full h-full"
          >
            <RobotSVG state={state} />
          </motion.div>
        </AnimatePresence>
      </motion.div>

      <motion.span
        key={`${state}-label`}
        initial={{ opacity: 0, y: 4 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, delay: 0.1 }}
        className={`text-[11px] font-mono text-center leading-tight px-2 ${meta.color}`}
      >
        {meta.text}
      </motion.span>
    </div>
  );
};
