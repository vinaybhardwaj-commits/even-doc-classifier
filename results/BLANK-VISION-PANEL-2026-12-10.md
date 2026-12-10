# Blank-page vision panel, 10 Dec 2026

Ten vision models from seven families judged the same 200 answer-key pages (20 gold blank or struck-through; gold = Opus 5.5 labels from the paper answer key). Same prompt for all, JSON {blank, struck_through}; a page counts as blank when either is true. Bedrock (ap-south-1) and Vertex (asia-south1) only. Script: classifier/panel/panel.py, scorer: classifier/panel/score.py.

```
model      n   tp fp fn  prec  recall
gemma3     200  17  7  3  0.71  0.85
gflash     200  19  7  1  0.73  0.95
glite      200  20 13  0  0.61  1.00
haiku      163   1  1 19  0.50  0.05
kimi       200  17  5  3  0.77  0.85
mistral3   200  19 16  1  0.54  0.95
novapro    200  13  2  7  0.87  0.65
opus       187   8  3 12  0.73  0.40
qwen3vl    200  17 11  3  0.61  0.85
sonnet     182   5  3 15  0.62  0.25

best panels (F1, recall, precision, size, votes needed, members, tp fp fn)
0.92 0.90 0.95 k=3 need=2 kimi+mistral3+novapro 18 1 2
0.92 0.90 0.95 k=3 need=2 gemma3+mistral3+novapro 18 1 2
0.92 0.85 1.00 k=5 need=4 gemma3+glite+mistral3+novapro+qwen3vl 17 0 3
0.92 0.85 1.00 k=5 need=4 gemma3+glite+kimi+mistral3+novapro 17 0 3
0.92 0.85 1.00 k=5 need=4 gemma3+gflash+glite+mistral3+novapro 17 0 3
0.92 0.85 1.00 k=3 need=3 gemma3+glite+mistral3 17 0 3
0.90 0.95 0.86 k=3 need=2 glite+mistral3+novapro 19 3 1
0.89 0.85 0.94 k=5 need=4 gflash+glite+mistral3+novapro+qwen3vl 17 1 3
all 7 models, >= 1 votes: tp 20 fp 34 fn 0 prec 0.37 recall 1.00
all 7 models, >= 2 votes: tp 20 fp 12 fn 0 prec 0.62 recall 1.00
all 7 models, >= 3 votes: tp 20 fp 7 fn 0 prec 0.74 recall 1.00
all 7 models, >= 4 votes: tp 19 fp 4 fn 1 prec 0.83 recall 0.95
all 7 models, >= 5 votes: tp 17 fp 4 fn 3 prec 0.81 recall 0.85
all 7 models, >= 6 votes: tp 15 fp 0 fn 5 prec 1.00 recall 0.75
all 7 models, >= 7 votes: tp 11 fp 0 fn 9 prec 1.00 recall 0.55
```

Findings
- Claude models (Haiku, Sonnet, Opus 5.5) under-call blank pages (recall 0.05-0.40): they treat a printed form with a stamp or a stray mark as filled. They are the wrong tool for this check.
- Best single model: Gemini 3.5 flash (precision 0.73, recall 0.95).
- Panel vote across the 7 non-Claude models, at least 4 of 7 saying blank: precision 0.83, recall 0.95. This rule was not tuned per model, so it is the safer choice than the best 3-model combinations (F1 0.92), which were picked on the same 200 pages.
- Caveat: gold comes from one Opus pass with the form catalogue; it needs an independent check on held-out pages.
