# Prism Evaluation Results

- **Mode**: `real_llm:groq/qwen/qwen3.8-27b` | **Corpus**: 10 PDFs (3 clean) | **Total Audit Time**: 721.16s
- **Test-Stub Disclaimer:** When `Mode` is `fake_llm`, results use deterministic regex stubs (`FakeLLMClient`) on 10 small synthetic PDFs to test pipeline wiring, normalization, deterministic checks, and embedding candidate selection at zero API cost. **They do not measure real-world LLM extraction or semantic accuracy.** Run `make eval-real` to evaluate a live LLM.

## Summary (Deterministic vs Semantic)

| Group | TP | FP | FN | Precision | Recall | F1 | FP / Clean Doc | Tokens | Cost (USD) | Time (s) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic (all 4 checks) | 8 | 0 | 4 | 1.000 | 0.667 | 0.800 | 0.000 | 25493 | $0.0000 | 721.16 |
| Semantic (`llm_pair`) | 3 | 0 | 2 | 1.000 | 0.600 | 0.750 | 0.000 | 9998 | $0.0000 | 721.16 |
| **Overall (combined)** | 11 | 0 | 6 | 1.000 | 0.647 | 0.786 | 0.000 | 35491 | $0.0000 | 721.16 |

## Per-Detector Breakdown

| Detector | Issue Type | TP | FP | FN | Precision | Recall | F1 | FP / Clean Doc |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic | `same_metric_conflict` | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| Deterministic | `sum_mismatch` | 2 | 0 | 1 | 1.000 | 0.667 | 0.800 | 0.000 |
| Deterministic | `percent_mismatch` | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| Deterministic | `date_order` | 0 | 0 | 3 | 0.000 | 0.000 | 0.000 | 0.000 |
| Semantic (`llm_pair`) | `semantic_contradiction` | 3 | 0 | 2 | 1.000 | 0.600 | 0.750 | 0.000 |

## Per-Document Breakdown

| Document | Clean | Det (TP/FP/FN) | Sem (TP/FP/FN) | Time (s) | Missed Issues |
| :--- | :---: | :---: | :---: | ---: | :--- |
| `01_phase2_planted_errors.pdf` | No | 3/0/1 | 2/0/0 | 32.30 | `date_order` (p1: April 30, 2025) |
| `02_balance_sheet_subtotals.pdf` | No | 2/0/0 | 0/0/0 | 97.23 | — |
| `03_growth_metrics.pdf` | No | 2/0/0 | 0/0/0 | 81.78 | — |
| `04_project_schedule.pdf` | No | 0/0/2 | 0/0/0 | 62.67 | `date_order` (p1: May 20, 2025), `date_order` (p2: 2026-02-15) |
| `05_cross_page_metrics.pdf` | No | 1/0/0 | 0/0/0 | 86.52 | — |
| `06_policy_contradictions.pdf` | No | 0/0/0 | 1/0/1 | 32.69 | `semantic_contradiction` (p1: production databases) |
| `07_borderless_and_edge_cases.pdf` | No | 0/0/1 | 0/0/1 | 85.39 | `sum_mismatch` (p1: 90), `semantic_contradiction` (p1: refunds) |
| `08_clean_quarterly_report.pdf` | Yes | 0/0/0 | 0/0/0 | 76.80 | — |
| `09_clean_service_agreement.pdf` | Yes | 0/0/0 | 0/0/0 | 47.52 | — |
| `10_clean_operations_summary.pdf` | Yes | 0/0/0 | 0/0/0 | 118.28 | — |
