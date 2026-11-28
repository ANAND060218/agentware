"""AegisOps agent engine — bounded state machine.

States: DETECT -> INVESTIGATE -> DIAGNOSE -> REPAIR -> VERIFY -> REPORT | ESCALATE

Stop reasons (typed):
  FIXED, ESCALATED, REFUSED_BY_POLICY, LOW_CONFIDENCE,
  BUDGET_EXCEEDED, TIMEOUT, KILLED
"""
