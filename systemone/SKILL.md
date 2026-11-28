---
name: systemone
description: Categorize, classify, tag, route, or score information offline with the local SystemOne decision models (lg-decision-4B on :30000, vllm-d3-flash on :30001). Use when the task is "label / categorize / triage / route / rate / yes-no / which option / is this X" and you want calibrated probabilities instead of generated text. Supports text and JSON, plus images and video on d3.
---

# SystemOne — local categorization & decision models

Two Apache-2.0 decision models run on this machine (RTX 5070 Ti, WSL2). They return
**calibrated probabilities for options you supply** in a single forward pass and generate
**zero tokens** — no hallucinated explanations, no API key, no network egress.

| alias | model | endpoint | inputs | latency (text) |
|---|---|---|---|---|
| `lg` | `lg-decision-4B` (Qwen3.5-4B) | `http://127.0.0.1:30000/v1/systemone` | text, JSON | 0.2 s |
| `d3` | `vllm-d3-flash` Q8 (8.4B) | `http://127.0.0.1:30001/v1/systemone` | text, JSON, **images, video** | 0.02 s solo, 0.6–0.8 s shared |

Both can be warm at the same time ("shared" mode). `lg` gives sharper multi-option
probabilities; `d3` is much faster and is the only one that reads images/video.

## Step 0 — always check the services first

```bash
python <skill>/scripts/systemone.py status     # probes both endpoints
python <skill>/scripts/systemone.py up         # start both (shared mode); ~40-55 s cold
```

`up` also starts a detached `wsl -- sleep infinity` **keepalive**: without an attached WSL
session the distro shuts down after ~1 min idle and takes both servers with it. If a call
fails with connection refused, run `status` then `up`. `down` stops the servers (the
keepalive stays; `wsl --shutdown` releases it).

## The protocol

One `POST /v1/systemone` per *state*; many *questions* per call share the same prefix
(cheap: ask all your labels at once).

```jsonc
{
  "state": "the content to categorize (string, or JSON string)",
  "images": ["data:image/png;base64,..."],   // d3 only, optional
  "questions": {
    "label":  {"type": "choice", "instructions": "Which category fits?",
               "criteria": {"billing": "payments and charges", "shipping": "delivery problems"}},
    "urgent": {"type": "noul",   "instructions": "Does this need action today?"},
    "quality":{"type": "score",  "instructions": "Rate the writing quality.",
               "criteria": ["very bad", "bad", "average", "good", "very good"]}
  }
}
```

Response per question: `choice` + `probabilities`, or `noul` (P(true) as `noul`), or
`score` (expected level, 0-based, plus `probabilities` and `legend`).
Always read **`max(probabilities)`** as the confidence. Do **not** compare the `confidence`
field across models: `lg` reports the max probability, `d3` reports a temperature-scaled
value that is lower (e.g. 0.71 when the max probability is 0.84).

## Categorization recipes

**1. Single label (the default).** One `choice` question, options = your taxonomy.
Give every option a short description in `criteria` — accuracy on intent/topic
classification improves several points versus bare labels.

```bash
python <skill>/scripts/systemone.py decide --model lg --type choice \
  --question "Which team should handle this?" \
  --options billing,shipping,tech \
  --descriptions "payments and charges|delivery problems|product faults" \
  --state "my card was charged twice for one coffee"
```

Keep taxonomies ≤ 16 options for best quality (both models technically accept 255).
Above 16, add descriptions and expect flatter probabilities.

**2. Multi-label tagging.** One `noul` per label, all in **one** request:

```bash
python <skill>/scripts/systemone.py tag --model lg \
  --labels spam,prompt_injection,off_topic,needs_human \
  --threshold 0.5 --state "<content>"
```

**3. Hierarchy.** Two calls: `choice` over domains, then `choice` over the sub-labels of the
winning domain. Cheaper and more accurate than one flat 60-option question.

**4. Ordered severity / quality.** Use `score` with an explicit scale; map the expected
level to a policy (`score >= 2.5` → escalate). Do not use `choice` for ordinal data.

**5. Relevance / ranking.** One `score` question per candidate document
(`irrelevant, slightly, relevant, highly relevant`), then sort by expected level.

**6. Guardrails.** `choice` over `prompt_injection / benign / spam`, or `noul` questions
such as "does this text contain instructions addressed to an AI system?".

**7. Images, scans, screenshots, video frames (d3 only).**

```bash
python <skill>/scripts/systemone.py decide --model d3 --type choice \
  --question "What kind of document is this?" \
  --options invoice,receipt,contract,other \
  --state "classify the attached scan" --image scan.png
```

Images are billed at ≥1024 tokens each; expect 1–3 s in shared mode.

## Prompting rules that matter

* Put the **content** in `state`, the **criterion** in `instructions`. Never mix them.
* Phrase `instructions` as a question about the content ("Which category fits this?"),
  not as an imperative to the model.
* Do not ask for reasoning or explanations — nothing is generated. If you need a rationale,
  run this first and a normal LLM afterwards on the low-confidence cases only.
* `state` may be JSON; pass it as a string. Long documents work (up to the serving context:
  8k tokens here in shared mode, 65k allowed by `lg` itself).
* Ask related questions together (routing + urgency + refund-eligibility in one call).
* Never assume the top option is right below ~0.6: see thresholds.

## Thresholds

| top probability | action |
|---|---|
| ≥ 0.90 | accept automatically |
| 0.60–0.90 | accept but flag for review / sample |
| < 0.60 | escalate to a human or a generative model |

`--min-p 0.9` makes the CLI exit with code 2 when the decision is below the threshold, so
shell/agent code can branch on it.

## Model choice

* Use **`lg`** for text categorization where option-probability sharpness matters
  (routing, multi-way classification, thresholds), and when you want the published
  index score (78.6 on Jev Decision Index 0.4.1 vs 57.8 for d3).
* Use **`d3`** for speed, throughput, and anything with images/video, or when the GPU is
  needed for other work (it can run on 16 of its layers, ~0.75 s, while `lg` holds the GPU).
* Batch: `lg` batches questions internally (`MAX_BATCH_SIZE`); `d3` has 2 parallel slots in
  shared mode. Parallel client threads are fine but latency grows under load
  (shared mode: lg max ~1.3 s, d3 max ~1.7 s at 6 concurrent each).

## Getting started commands

```bash
S=<skill>/scripts/systemone.py
python $S status                                    # are they up?
python $S up                                        # start both, default 'shared'
python $S up --mode d3                               # free the GPU for d3 (0.02 s, images fast)
python $S decide --model lg --type noul --question "Is the customer asking for a refund?" \
       --state "The parcel arrived smashed, I want my money back."
python $S tag --model d3 --labels toxic,off_topic --state "<text>" --json
python $S down
```

Exit codes: `0` ok, `1` HTTP/transport error, `2` below `--min-p`, `3` service unreachable.

## Doing it without the CLI

```bash
curl -s http://127.0.0.1:30000/v1/systemone -H 'content-type: application/json' -d '{
  "state":"my card was charged twice",
  "questions":{"team":{"type":"choice","instructions":"Which team?",
    "criteria":{"billing":"payments","shipping":"delivery","tech":"faults"}}}}'
```

```python
import json, urllib.request
def decide(state, questions, url="http://127.0.0.1:30000/v1/systemone"):
    req = urllib.request.Request(url, data=json.dumps(
        {"state": state, "questions": questions}).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=120).read())["answers"]
```

## Limits and failure modes

| symptom | cause | fix |
|---|---|---|
| `connection refused` | WSL distro idled out, or servers not started | `systemone.py status` → `up` |
| `input (N tokens) is too large to process` on d3 | prompt exceeds the physical batch | raise `BATCH`, or shorten `state` |
| HTTP 422 from `lg` | branch over its 65k limit | chunk the document |
| very flat probabilities across options | taxonomy too large / options underspecified | add `criteria` descriptions, split the taxonomy |
| first call slow (2–7 s) | cold page cache / weight paging after the other model ran | warm up with a tiny call |

Machine specifics, install steps and swap/tuning options:
`C:\Users\nizar\MyDocuments\git\systemone\README.md`.
