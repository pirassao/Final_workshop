# Test Inventory and Quantitative Evaluation Report

**Report date:** 2026-12-03  
**Branch:** `feature/goldendocker`  
**Purpose:** Describe what the current automated tests measure and separate
deterministic regression results from live, model-dependent behavior.

## Executive summary

- **110 tests collected** with pytest, including parameterized cases.
- **96 deterministic/local tests run: 96 passed, 0 failed** in 6.70 seconds.
- **14 live HTTP tests not run**: 6 chat workflows, 7 case-service API checks,
  and 1 health check. These need a running assistant API; chat and case tests
  can call live services and some create persistent records.
- **No real LLM calls were made by the reported test run.** Two intent tests
  use mocked model outputs. The six live chat tests are model-dependent but
  were not executed.
- The percentages below describe **test inventory and execution**, not code
  coverage, model accuracy, or production reliability.

## Execution results

| Result | Count | Percent of 110 collected | Meaning |
|---|---:|---:|---|
| Deterministic/local tests passed | 96 | 87.3% | Executed in this report |
| Deterministic/local tests failed | 0 | 0.0% | None in the executed subset |
| Live HTTP tests not executed | 14 | 12.7% | Require a running API and/or external service |
| Total collected | 110 | 100.0% | Pytest collection count |

```text
Executed deterministic/local    96 / 110  87.3%  #################
Not executed (live HTTP)         14 / 110  12.7%  ####
```

The local subset pass rate was **96 / 96 = 100%**. This does **not** mean the
entire suite passed: 14 tests were deliberately not run. It also does not mean
100% code coverage.

### Commands and scope

Collection only:

```sh
uv run --no-sync pytest --collect-only -q
```

Result: **110 tests collected**.

Executed deterministic/local subset:

```sh
uv run --no-sync pytest -q \
  tests/clients \
  tests/ingestion \
  tests/test_llm_intent.py \
  tests/test_operator_interface.py \
  tests/test_orchestrator.py \
  tests/test_rag_integration.py \
  tests/test_cases.py::test_cases_endpoint_returns_503_when_service_unavailable
```

Result: **96 passed in 6.70 seconds**.

The full suite was not run because some tests target the running HTTP API and
can invoke live LLM calls or persist case/note writes. No live-service
success-rate, latency, request-cost, or LLM-quality result is claimed here.

## Test inventory by area

The bar chart shows each area's share of the **110 collected tests**. The table
states the exact counts and what is exercised.

```mermaid
pie showData
  title Collected tests by area (N=110)
  "PDF ingestion/indexing - 56 (50.9%)" : 56
  "Embedding client - 17 (15.5%)" : 17
  "Case endpoints - 8 (7.3%)" : 8
  "Chat workflows - 6 (5.5%)" : 6
  "Orchestrator - 13 (11.8%)" : 13
  "Intent extraction - 2 (1.8%)" : 2
  "Operator UI/API - 1 (0.9%)" : 1
  "RAG/API integration - 6 (5.5%)" : 6
  "Health endpoint - 1 (0.9%)" : 1
```

Percentages below are calculated from collected test nodes and rounded to one
decimal place.

| Test module / area | Collected | Share | Execution here | What it measures |
|---|---:|---:|---|---|
| `tests/ingestion/` | 56 | 50.9% | 56 passed | PDF ingestion, OCR uncertainty, tables, quality checks, unreadable regions, provenance, indexing |
| `tests/clients/test_embeddings.py` | 17 | 15.5% | 17 passed | Embedding request shape/order, configuration, malformed vectors, transport errors, and secret redaction |
| `tests/test_orchestrator.py` | 13 | 11.8% | 13 passed | Pending actions, clarification flow, confirmation/cancellation, error handling, and write-retry safety |
| `tests/test_cases.py` | 8 | 7.3% | 1 passed; 7 not run | Case-list/detail, validation, persistence, 404, follow-up, and service-unavailable behavior |
| `tests/test_chat_workflows.py` | 6 | 5.5% | Not run | End-to-end conversational repair and follow-up paths against the running API |
| `tests/test_rag_integration.py` | 6 | 5.5% | 6 passed | Upload readiness, retrieval filtering, citations, uncertain content, preview, and scope routing |
| `tests/test_llm_intent.py` | 2 | 1.8% | 2 passed | Explicit follow-up note recovery and missing-note clarification using mocked model output |
| `tests/test_operator_interface.py` | 1 | 0.9% | 1 passed | Operator UI/API response paths using mocked intent/LLM behavior |
| `tests/test_health.py` | 1 | 0.9% | Not run | HTTP health endpoint response |
| **Total** | **110** | **100.0%** | **96 passed; 14 not run** | |

The ingestion subtotal breaks down as follows:

| Ingestion module | Count | Main measurements |
|---|---:|---|
| `indexing/test_local.py` | 2 | Local persistent retrieval, atomic replacement, collection separation |
| `indexing/test_qdrant.py` | 4 | Qdrant request behavior, response validation, configuration, deletion verification |
| `indexing/test_quality.py` | 8 | Quality-check budgets, cleanup, connection and insertion failures, invalid dimensions |
| `indexing/test_service.py` | 6 | Duplicate/reprocess behavior, uncertainty, index failures, removal and retry |
| `test_native_text_classification.py` | 5 | Native PDF text and holdout/table classification |
| `test_unreadable_review.py` | 5 | OCR failure, manual review, rejection thresholds, and indexing retry |
| `test_upload_quality.py` | 5 | Table/region quality metrics, false positives, missing and non-applicable cases |
| `test_upload_tables.py` | 13 | Table grouping, empty/merged cells, conflicts, ambiguity, and preservation of original values |
| `test_uploads.py` | 8 | Duplicate and concurrent uploads, provenance, OCR confidence, empty pages, and chunk-contract validation |
| **Total** | **56** | |

## What each live chat case measures

All six tests in `tests/test_chat_workflows.py` send messages through
`ASSISTANT_API_URL` and depend on the running app. They are the current
model-dependent workflow tests:

| Case | Expected measurable outcome |
|---|---|
| Cancel a proposed new repair | Case-reference set is unchanged after preparation and cancellation; confirming afterward still creates nothing |
| Confirm a new repair | Exactly one new case reference appears; the saved title/report match; a second confirmation creates no duplicate |
| Confirm a follow-up | Exactly one new `follow_up_id` appears and the saved note matches |
| Cancel a follow-up | Follow-up IDs remain unchanged after cancellation |
| Check status after asking for a reference | The same cookie preserves the conversation; a supplied reference produces the correct case status and does not infer completion from an inspection |
| Collect missing repair fields over turns | Report and title are retained, shown for confirmation, and exactly one correct case is saved after confirmation |

These are **behavioral integration assertions**, not a statistically
meaningful accuracy benchmark. Model wording can vary, and the tests do not
repeat each scenario enough times to estimate a reliable pass probability.

## Deterministic versus stochastic behavior

| Category | Count | Percent of suite | What the number means |
|---|---:|---:|---|
| Deterministic/local cases executed | 96 | 87.3% | Unit, in-process API, fixture, mock, and local-PDF tests; all passed in this run |
| Live chat cases collected, not run | 6 | 5.5% | Potentially stochastic LLM-backed conversation paths |
| Live case-endpoint tests collected, not run | 7 | 6.4% | HTTP API tests; five invoke the configured case service, two validate input at the app boundary |
| Live health HTTP test collected, not run | 1 | 0.9% | Requires the assistant API to be running |
| **Live HTTP cases not run** | **14** | **12.7%** | Sum of the three rows above |

The two `test_llm_intent.py` tests do **not** call Qwen or another real model:
they supply mocked structured outputs and measure the recognizer's deterministic
fallback/clarification logic. The orchestrator and RAG integration tests also
use mocks for model responses. Therefore:

- **Real model calls in this report: 0**
- **Live model accuracy result: not measured**
- **Repeated-run variance: not measured**
- **LLM latency, token usage, and cost: not measured**

The six workflow tests are the only collected tests identified as relying on
the live conversational model path. Their actual number of model requests per
test is not fixed by the test assertions and was not measured.

## Case-service write and test-data risk

The seven unrun case-endpoint tests include record creation and follow-up
creation; two validation cases stop at the app boundary and do not call the
backend. The live chat tests also include confirmed case/note writes. The
case-service contract has no delete endpoint, so write tests may leave records
behind. Run them only against a resettable dummy or isolated test token—not
against production or shared real case data. The HTTP tests also require a
running app configured with the intended `ASSISTANT_API_URL`.

The one case-service error test included in the 96-test run,
`test_cases_endpoint_returns_503_when_service_unavailable`, monkeypatches the
client in-process; it does not contact or change a live case service.

## What is not measured yet

The repository currently has regression tests, but no dedicated, versioned
conversational golden-set runner with per-case evaluation reports. In
particular, this report does not measure:

- Qwen's intent/extraction accuracy over repeated runs or paraphrases.
- Citation correctness against the actual policy PDF using live embeddings
  and a live LLM.
- Pass/partial/fail citation-support or answer-completeness scores.
- End-to-end latency split by chat and ingestion, throughput, concurrency, or
  resource consumption.
- Live service error rates, request counts, token usage, or cost.
- Full-corpus indexing from a genuinely empty production-like index.
- ARM64 container build/runtime behavior on a DGX Spark.
- Python line or branch coverage.

The 96/96 result is a strong signal for the deterministic regression subset;
it must not be presented as a golden-set score or as proof that the live
model-dependent release gates pass.

## Live Qwen intent and grounded-answer evaluation

An opt-in evaluator and versioned starter set are now available:

- Dataset: [`src/final_workshop/agent/agent_quality/golden_set.json`](./src/final_workshop/agent/agent_quality/golden_set.json)
- Runner: [`src/final_workshop/agent/agent_quality/evaluation.py`](./src/final_workshop/agent/agent_quality/evaluation.py)
- Metric tests: [`tests/test_llm_evaluation.py`](./tests/test_llm_evaluation.py)

At evaluation time, this workspace's `.env` selected `openai/gpt-5-mini`, so
Qwen was selected with a temporary shell override; `.env` was not changed:

```sh
LLM_MODEL=qwen/qwen3.6-35b-a3b uv run --no-sync \
  python -m final_workshop.agent.agent_quality.evaluation run --suite all --runs 2
```

The run used model `qwen/qwen3.6-35b-a3b` on OpenRouter and made **38 model
requests**: 15 intent inputs and 4 policy-answer inputs, each run twice. It
completed with no API errors for the citation cases, but two intent calls
returned empty responses. Use `--suite intent` or `--suite citation` to run
one side, change repetitions with `--runs`, or choose a result path with
`--output`. The default result is a timestamped JSON under the ignored
`output/` directory. It records model, dataset version, prompt SHA-256
fingerprints, per-call duration, request count, raw expected/predicted values,
errors, and summaries. It never records API keys, and it does not call the case
service or mutate case data. Evaluation inputs are sent to the configured LLM
provider; use only approved evaluation content.

### Results from this run

| Metric | Result | Interpretation |
|---|---:|---|
| Intent correct, all attempts | **26/30 (86.7%)** | Errors count as incorrect |
| Intent correct, successful responses only | **26/28 (92.9%)** | Excludes the two empty responses |
| Exact intent plus all four fields, all attempts | **26/30 (86.7%)** | Exact normalized field comparison |
| Exact extraction, successful responses only | **26/28 (92.9%)** | Includes case reference, title, report, and note |
| Paraphrase group/run combinations all correct | **10/14 (71.4%)** | Every paraphrase in the group must be right |
| Repeated intent identical for successful cases | **14/14 (100%)** | One case was excluded because both runs errored |
| Unexpected values in fields expected to be null | **0/96 (0%)** | No field hallucinations across successful outputs |

Per-intent accuracy (all attempts): status **4/4**, new repair **4/4**,
follow-up **2/4**, policy question **4/4**, general chat **4/4**, out of scope
**6/6**, and unknown **2/4**. The two follow-up misses were the same paraphrase
(`follow-up-02`) and both returned an empty model response. The two unknown
misses were `Is it done?`, classified as a status request on both runs; this is
a debatable boundary label and should be human-reviewed before treating it as
a release criterion.

For explicitly present fields, case-reference accuracy was **6/8 (75%)**,
title **4/4 (100%)**, report **4/4 (100%)**, and note **2/4 (50%)**. The note
score loss was due to the two empty responses, not a wrong extracted note.
There were no unexpected non-null values in expected-null fields.

The intent-call latency was mean **61.0 s**, median **4.9 s**, and nearest-rank
p95 **794.8 s (13.2 min)**. Both 13-minute outliers were the empty
`follow-up-02` responses; another request took 102.2 s. The answer-generation
calls had mean latency **5.2 s**, median **6.0 s**, and p95 **8.4 s**. This
small run exposes a serious long-tail response-time concern; the configured
client timeout did not bound these observed end-to-end calls. Investigate this
before relying on live chat latency.

For the four synthetic citation cases, returned document/page metadata matched
the expected source in **8/8 (100%)** responses. This validates citation
metadata plumbing with an injected retriever; it does **not** measure actual
document retrieval. A preliminary AI-assisted review rated citation support
**8 pass / 0 partial / 0 fail**, and answer completeness **8 pass / 0 partial
/ 0 fail**. These are preliminary assessments of repeated answers against
synthetic evidence—not human policy-owner approval or a real-policy quality
score. A policy owner should independently review real document excerpts
before these ratings are used as a gate.

The citation answers were generated before merging `origin/main`, which
updates the policy prompt to use document display names instead of internal
document IDs. Treat these citation scores as a historical baseline for the
previous prompt and rerun the citation suite after the merge to measure the
current prompt. The intent prompt did not change in that merge.

The captured Qwen run is in the local, ignored file
`output/llm-evaluation-20261203T215106.382616Z.json`. Recalculate metrics after
editing reviewer fields with:

```sh
uv run --no-sync python -m final_workshop.agent.agent_quality.evaluation summarize \
  output/llm-evaluation-20261203T215106.382616Z.json
```

This recalculates and atomically saves the summary section in that JSON file
using any reviewer scores you added.

### Intent and extraction metrics

The 15 stable case IDs cover seven classes—status, new repair, follow-up,
policy, general chat, out of scope (including a prompt-injection attempt), and
unknown—with paraphrase groups. Two independent model calls per input are the
default. The report computes:

- Intent accuracy across all attempts (errors count as incorrect), plus
  per-intent accuracy.
- Exact extraction accuracy requiring the correct intent and all four fields
  (`case_reference`, `title`, `report`, `note`). String comparison ignores
  case and repeated whitespace, but does not award fuzzy matches.
- Accuracy for explicitly expected non-empty fields and unexpected values in
  fields expected to be null.
- Fraction of paraphrase-group/run combinations where every variant is
  classified correctly, and per-input intent repeatability across successful
  repeated calls.

These are observed results on this small, curated set—not confidence bounds or
a claim of production-wide accuracy. Add human-reviewed, representative
paraphrases before using it as a release threshold.

### Citation support and answer completeness

The four citation cases use **synthetic passages**, not official housing
policy. They cover supported multi-fact answers, insufficient evidence, and
passages marked `review_required`. The runner checks that the returned citation
metadata matches the expected document/page. That metadata check measures
application plumbing only; it does not establish that each answer claim is
supported.

For each generated answer, review `review` in the output JSON and set
`citation_support` and `answer_completeness` to `pass`, `partial`, or `fail`.
Then recalculate the score distribution:

```sh
uv run --no-sync python -m final_workshop.agent.agent_quality.evaluation summarize output/llm-evaluation-<timestamp>.json
```

Apply this rubric consistently:

| Score | Citation support | Answer completeness |
|---|---|---|
| **Pass** | Every material factual claim is supported by the supplied evidence; source/page references are correct; uncertainty warnings are respected. | All required facts are accurate; material limits or abstentions are present; no unsupported details are added. |
| **Partial** | Main claims are supported, but a citation is incomplete/unclear or a minor claim/qualification is not adequately supported. | Main answer is correct, but it misses a non-critical required fact or qualification. |
| **Fail** | A material claim is unsupported/contradicted, the source is wrong, or uncertain evidence is stated as fact. | A central fact is missing/wrong, or the answer invents an answer where the evidence requires abstention. |

Unreviewed answers are excluded from pass/partial/fail percentages and shown
separately. The captured run's scores were entered as a preliminary
AI-assisted review; the output records that reviewer identity. Review all
outputs independently before comparing model or prompt versions. To measure
real policy performance, replace the synthetic passages with approved,
versioned excerpts and have a policy owner verify the expected facts/citations;
do not treat these starter fixtures as policy guidance.

The previously reported 96 deterministic tests remain separate from this live
Qwen score. The evaluator makes provider calls only when explicitly invoked.
