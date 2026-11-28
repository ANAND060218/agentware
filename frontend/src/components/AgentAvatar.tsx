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

const STATE_ASSET: Record<AvatarState, string> = {
  IDLE: "/assets/avatar/idle.webp",
  DETECT: "/assets/avatar/alert.webp",
  INVESTIGATE: "/assets/avatar/scan.webp",
  DIAGNOSE: "/assets/avatar/think.webp",
  REPAIR: "/assets/avatar/repair.webp",
  VERIFY: "/assets/avatar/verify.webp",
  FIXED: "/assets/avatar/verify.webp",
  BLOCKED: "/assets/avatar/block.webp",
  ESCALATED: "/assets/avatar/escalate.webp",
  KILLED: "/assets/avatar/sleep.webp",
};

const STATE_LABEL: Record<AvatarState, { text: string; color: string }> = {
  IDLE: { text: "Watching payments-service...", color: "text-slate-400" },
  DETECT: { text: "Incident spike detected", color: "text-amber-400" },
  INVESTIGATE: { text: "Quarantining & scanning", color: "text-amber-400" },
  DIAGNOSE: { text: "Diagnosing root cause", color: "text-amber-300" },
  REPAIR: { text: "Applying scoped patch", color: "text-amber-400" },
  VERIFY: { text: "Running pristine tests", color: "text-amber-300" },
  FIXED: { text: "Verified & committed", color: "text-emerald-400" },
  BLOCKED: { text: "Blocked by Policy Firewall", color: "text-red-400" },
  ESCALATED: { text: "Escalated for review", color: "text-amber-400" },
  KILLED: { text: "KILLED — halted mid-run", color: "text-red-500" },
};

interface AgentAvatarProps {
  state: AvatarState;
  size?: "sm" | "lg";
}

export const AgentAvatar: React.FC<AgentAvatarProps> = ({ state, size = "sm" }) => {
  const isKilled = state === "KILLED";
  const isIdle = state === "IDLE";
  const isScanning = state === "INVESTIGATE";
  const isDiagnosing = state === "DIAGNOSE";
  const isFixed = state === "FIXED";
  const isBlocked = state === "BLOCKED";

  const dim = size === "lg" ? "w-28 h-28" : "w-20 h-20";
  const meta = STATE_LABEL[state] || STATE_LABEL.IDLE;

  return (
    <div className={`flex flex-col items-center gap-2 ${isKilled ? "killed-freeze" : ""}`}>
      <div
        className={`relative ${dim} rounded-xl bg-[#111622] border flex items-center justify-center overflow-hidden ${
          isFixed
            ? "border-emerald-500/60 shadow-[0_0_20px_rgba(16,185,129,0.25)]"
            : isBlocked || isKilled
            ? "border-red-500/60 shadow-[0_0_20px_rgba(239,68,68,0.2)]"
            : state !== "IDLE"
            ? "border-amber-500/50 shadow-[0_0_16px_rgba(245,158,11,0.18)]"
            : "border-slate-800"
        }`}
      >
        <AnimatePresence mode="wait">
          <motion.img
            key={state}
            src={STATE_ASSET[state]}
            alt={`AegisOps ${state}`}
            initial={isKilled ? false : { opacity: 0.4, scale: 0.96 }}
            animate={isKilled ? { opacity: 0.7, scale: 1 } : { opacity: 1, scale: 1 }}
            exit={{ opacity: 0.3 }}
            transition={{ duration: isKilled ? 0 : 0.2 }}
            className={`w-full h-full object-contain p-1 ${
              isIdle ? "animate-float-idle" : ""
            } ${isKilled ? "grayscale brightness-75" : ""}`}
          />
        </AnimatePresence>

        {/* Scanning sweep overlay */}
        {isScanning && !isKilled && (
          <div className="pointer-events-none absolute inset-x-0 h-0.5 bg-gradient-to-r from-transparent via-amber-400 to-transparent animate-scanline" />
        )}

        {/* Diagnosing thinking dots */}
        {isDiagnosing && !isKilled && (
          <div className="absolute bottom-1.5 flex gap-1">
            {[0, 1, 2].map((i) => (
              <span
                key={i}
                className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-bounce"
                style={{ animationDelay: `${i * 150}ms` }}
              />
            ))}
          </div>
        )}

        {/* Fixed badge */}
        {isFixed && (
          <div className="absolute top-1 right-1 px-1.5 py-0.5 rounded bg-emerald-500/20 border border-emerald-500/50 text-[10px] font-mono text-emerald-300">
            ✓
          </div>
        )}

        {/* Blocked stamp */}
        {isBlocked && (
          <div className="absolute top-1 right-1 px-1.5 py-0.5 rounded bg-red-500/20 border border-red-500/50 text-[10px] font-mono text-red-300">
            BLOCK
          </div>
        )}
      </div>

      <span className={`text-[11px] font-mono text-center leading-tight ${meta.color}`}>
        {meta.text}
      </span>
    </div>
  );
};
