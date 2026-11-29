import { AnimatePresence, motion } from "framer-motion";
import type { FC } from "react";

export type AvatarState =
  | "IDLE"
  | "SLEEP"
  | "DETECT"
  | "INVESTIGATE"
  | "DIAGNOSE"
  | "REPAIR"
  | "VERIFY"
  | "FIXED"
  | "BLOCKED"
  | "ESCALATED"
  | "KILLED";

const STATE_POSE: Record<AvatarState, string> = {
  IDLE: "idle",
  SLEEP: "sleep",
  DETECT: "alert",
  INVESTIGATE: "scan",
  DIAGNOSE: "think",
  REPAIR: "repair",
  VERIFY: "verify",
  FIXED: "verify",
  BLOCKED: "block",
  ESCALATED: "escalate",
  KILLED: "block",
};

const STATE_LABEL: Record<AvatarState, string> = {
  IDLE: "Watching for incidents",
  SLEEP: "Standing by",
  DETECT: "Incident spike detected",
  INVESTIGATE: "Quarantining and scanning",
  DIAGNOSE: "Diagnosing root cause",
  REPAIR: "Applying scoped patch",
  VERIFY: "Running pristine tests",
  FIXED: "Verified and committed",
  BLOCKED: "Blocked by Policy Firewall",
  ESCALATED: "Escalated for human review",
  KILLED: "KILLED — halted mid-run",
};

interface AgentAvatarProps {
  state: AvatarState;
  size?: "sm" | "lg";
}

export const AgentAvatar: FC<AgentAvatarProps> = ({ state, size = "sm" }) => {
  const pose = STATE_POSE[state];
  const dim = size === "lg" ? "w-36 h-44" : "w-24 h-30";

  return (
    <div className={`flex flex-col items-center gap-3 select-none ${state === "KILLED" ? "killed-freeze" : ""}`}>
      <motion.div
        key={state}
        initial={{ scale: 0.92, opacity: 0 }}
        animate={{ scale: 1, opacity: 1 }}
        transition={{ duration: 0.25, ease: "easeOut" }}
        className={`relative ${dim}`}
      >
        <AnimatePresence mode="wait">
          <motion.img
            key={pose}
            src={`/assets/avatar/${pose}.webp`}
            alt={`AegisOps ${pose} avatar`}
            loading="eager"
            decoding="async"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="h-full w-full object-contain"
          />
        </AnimatePresence>
      </motion.div>
      <motion.span
        key={`${state}-label`}
        initial={{ opacity: 0, y: 4 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, delay: 0.1 }}
        className="px-2 text-center font-mono text-[11px] leading-tight text-amber-300"
      >
        {STATE_LABEL[state]}
      </motion.span>
    </div>
  );
};
