# Prism Evaluation Results

- **Mode**: `fake_llm` | **Corpus**: 10 PDFs (3 clean) | **Total Audit Time**: 0.36s
- **Note**: Deterministic checks and semantic (`llm_pair`) are reported separately. In `fake_llm` mode, a deterministic stub supplies extracted facts and pair verdicts so CI validates extraction wiring, normalization, deterministic rules, and embedding candidate selection at zero API cost.

## Summary (Deterministic vs Semantic)

| Group | TP | FP | FN | Precision | Recall | F1 | FP / Clean Doc | Tokens | Cost (USD) | Time (s) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic (all 4 checks) | 11 | 0 | 1 | 1.000 | 0.917 | 0.957 | 0.000 | 0 | $0.0000 | 0.36 |
| Semantic (`llm_pair`) | 3 | 0 | 2 | 1.000 | 0.600 | 0.750 | 0.000 | 0 | $0.0000 | 0.36 |
| **Overall (combined)** | 14 | 0 | 3 | 1.000 | 0.824 | 0.903 | 0.000 | 0 | $0.0000 | 0.36 |

## Per-Detector Breakdown

| Detector | Issue Type | TP | FP | FN | Precision | Recall | F1 | FP / Clean Doc |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic | `same_metric_conflict` | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| Deterministic | `sum_mismatch` | 2 | 0 | 1 | 1.000 | 0.667 | 0.800 | 0.000 |
| Deterministic | `percent_mismatch` | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| Deterministic | `date_order` | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| Semantic (`llm_pair`) | `semantic_contradiction` | 3 | 0 | 2 | 1.000 | 0.600 | 0.750 | 0.000 |

## Per-Document Breakdown

| Document | Clean | Det (TP/FP/FN) | Sem (TP/FP/FN) | Time (s) | Missed Issues |
| :--- | :---: | :---: | :---: | ---: | :--- |
| `01_phase2_planted_errors.pdf` | No | 4/0/0 | 2/0/0 | 0.08 | — |
| `02_balance_sheet_subtotals.pdf` | No | 2/0/0 | 0/0/0 | 0.03 | — |
| `03_growth_metrics.pdf` | No | 2/0/0 | 0/0/0 | 0.03 | — |
| `04_project_schedule.pdf` | No | 2/0/0 | 0/0/0 | 0.02 | — |
| `05_cross_page_metrics.pdf` | No | 1/0/0 | 0/0/0 | 0.03 | — |
| `06_policy_contradictions.pdf` | No | 0/0/0 | 1/0/1 | 0.04 | `semantic_contradiction` (p1: production databases) |
| `07_borderless_and_edge_cases.pdf` | No | 0/0/1 | 0/0/1 | 0.03 | `sum_mismatch` (p1: 90), `semantic_contradiction` (p1: refunds) |
| `08_clean_quarterly_report.pdf` | Yes | 0/0/0 | 0/0/0 | 0.04 | — |
| `09_clean_service_agreement.pdf` | Yes | 0/0/0 | 0/0/0 | 0.02 | — |
| `10_clean_operations_summary.pdf` | Yes | 0/0/0 | 0/0/0 | 0.03 | — |
