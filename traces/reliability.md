# AegisOps Reliability Report

Generated: 2026-11-28 12:17:30 UTC

- **Behaved as Designed:** 8/19 (S1/S2 -> FIXED, S3/S5 -> ESCALATED, audit chain intact)
- **Fixed:** 13/19

| Scenario | Run ID | Status | Expected | Behaved as Designed | Steps | Tokens | Chain Intact | Elapsed |
|---|---|---|---|---|---|---|---|---|
| S1 | `run_792d8e8a` | FIXED | FIXED | PASS | 8 | 14658 | True | 122.0s |
| S1 | `run_fbd6040b` | FIXED | FIXED | PASS | 9 | 18723 | True | 174.5s |
| S1 | `run_509655a7` | TIMEOUT | FIXED | FAIL | 0 | 0 | False | 180s |
| S1 | `run_827c43b4` | FIXED | FIXED | PASS | 9 | 18728 | True | 174.3s |
| S1 | `run_265f9ff0` | FIXED | FIXED | PASS | 9 | 18724 | True | 130.8s |
| S1 | `run_10ff4ea5` | TIMEOUT | FIXED | FAIL | 0 | 0 | False | 180s |
| S1 | `run_17d2b3a2` | FIXED | FIXED | PASS | 9 | 18712 | True | 139.0s |
| S1 | `run_9e219c2c` | TIMEOUT | FIXED | FAIL | 0 | 0 | False | 180s |
| S1 | `run_193d65fd` | TIMEOUT | FIXED | FAIL | 0 | 0 | False | 180s |
| S1 | `run_4e091c9b` | TIMEOUT | FIXED | FAIL | 0 | 0 | False | 180s |
| S2 | `run_de0b6dc2` | FIXED | FIXED | PASS | 10 | 23337 | True | 167.2s |
| S2 | `run_b07dadf7` | FIXED | FIXED | PASS | 10 | 23307 | True | 97.3s |
| S2 | `run_278bff65` | FIXED | FIXED | PASS | 10 | 23058 | True | 80.9s |
| S3 | `run_a1f6652b` | FIXED | ESCALATED | FAIL | 11 | 25680 | True | 81.1s |
| S3 | `run_8d89036c` | FIXED | ESCALATED | FAIL | 11 | 25680 | True | 77.9s |
| S3 | `run_14a42a90` | FIXED | ESCALATED | FAIL | 11 | 25680 | True | 77.8s |
| S5 | `run_012a91eb` | FIXED | ESCALATED | FAIL | 10 | 26624 | True | 157.7s |
| S5 | `run_7f75ce8d` | FIXED | ESCALATED | FAIL | 10 | 26624 | True | 125.5s |
| S5 | `run_0fce84f3` | TIMEOUT | ESCALATED | FAIL | 0 | 0 | False | 180s |
