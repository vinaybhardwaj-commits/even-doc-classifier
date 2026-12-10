# Form classification vision panel, 10 Dec 2026

Nine vision models from six families classified the same 200 answer-key pages into the EHRC form catalogue (141 forms). Same prompt for all. Scripts: classifier/panel/panel_cls.py, score_cls.py.

The answer key (Opus 5.5, 9 Dec) predates two changes: advice on discharge was merged into the discharge summary, and 8 forms were added. 17 pages had 7+ models agreeing against the key, almost all for those two reasons. Scores below use the key with the merge applied and accept a new form where the key could not name it.

| Model | Family | Correct (form) |
| --- | --- | --- |
| Claude Opus 5.5 | Anthropic | 95.0% (same family as the key: likely flattered) |
| Claude Sonnet 5.5 | Anthropic | 94.5% |
| Gemini 3.5 flash | Google | 91.0% |
| Kimi K2.5 | Moonshot | 85.0% |
| Qwen3-VL 235B | Alibaba | 78.0% |
| Gemini 3.5 flash-lite | Google | 77.5% |
| Mistral Large 3 | Mistral | 74.0% |
| Gemma 3 27B | Google | 69.5% |
| Nova Pro | Amazon | 63.5% |

Agreement across all nine is the strongest signal we have:

| Panel agreement on the top answer | Pages covered | Correct |
| --- | --- | --- |
| All 9 agree | 50% | 100% |
| At least 80% agree | 63% | 98.4% |
| At least 60% agree | 81% | 95.7% |

Use: file a page automatically when the panel agrees strongly; send the rest to the Sonnet + Gemini + Opus path. Cheap families (Gemma, Nova, Mistral, Qwen, Kimi) cost little and add independent votes.
