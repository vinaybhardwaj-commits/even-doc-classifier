# OCR bake-off, 11 Dec 2026 (200 EHRC pages, dev set)

Numbers only; no page text or identifiers. Sample: 50 printed_filled, 50 handwritten, 30 tables, 30 poor_scans (by image stats), 20 kannada (Gemini Flash screen), 20 outside_reports. Id list kept off-repo with the PHI.

## Read this first
- **Reference bias.** The reference is Opus 5.5 reconciling Sonnet 5.5 and Opus 5.5 outputs (the two lowest-disagreement engines) against the image. Anthropic engines are therefore favoured, and field accuracy uses Opus field extraction from the image. Treat the gaps to Gemini and Qwen as upper bounds. The 40 highest-disagreement pages are listed off-repo for a human spot-check (not done).
- **Cost** uses assumed list prices (USD per 1M tokens in/out): Gemini Flash 0.30/2.50, Opus 5/25, Sonnet 3/15, Qwen3-VL 0.53/2.66. Unverified. Gemini token counts include thinking tokens. Reference build cost about $9.2. Whole bake-off about $25.
- Qwen3-VL: 7 of 200 pages failed after retries and are excluded from its rows.
- Gemini Flash CER is dominated by a failure tail (24% of pages above 50% CER; median 14.4%). Cause not diagnosed; the prompt may suit it poorly.

## Engines
| engine | status |
|---|---|
| Gemini 3.5 Flash (Vertex asia-south1) | run |
| Claude Opus 5.5, Sonnet 5.5 (Bedrock global) | run |
| Qwen3-VL 235B (Bedrock ap-south-1) | run |
| Gemini 3.5 Pro | skipped: 404 in asia-south1 and asia-southeast1 |
| AWS Textract | skipped: AccessDenied for role GCPBedrockRole |
| Mistral OCR | skipped: not offered on Bedrock in this account |
| Document AI OCR (location us, allowed by orchestrator) | NOT RUN: no processor exists in clinical-infra; my attempt to create one was blocked by the permission classifier. Adapter ready (set DOCAI_PROCESSOR_ID). |
| EVEN_PROD (FITZ else Document AI) and FITZ alone | NOT RUN: needs the processor. The sample is scanned PNGs with no text layer, so FITZ alone would return empty text and EVEN_PROD would equal Document AI. |

## Results

### ALL

| engine | n | CER | median CER | pages CER>50% | WER | field acc | Kannada CER | row layout | latency s | $/page |
|---|---|---|---|---|---|---|---|---|---|---|
| gflash | 200 | 47.6% | 14.4% | 24.0% | 83.6% | 88.2% | 38.5% | 78.0% | 11.3 | 0.0103 |
| opus | 200 | 10.6% | 1.1% | 3.0% | 17.2% | 95.5% | 4.5% | 93.4% | 7.9 | 0.0359 |
| sonnet | 200 | 9.3% | 3.5% | 2.5% | 13.0% | 95.2% | 11.8% | 86.4% | 5.4 | 0.0207 |
| qwen3vl | 193 | 24.0% | 17.6% | 14.0% | 35.1% | 79.2% | 66.6% | 59.1% | 10.5 | 0.0024 |

### handwritten

| engine | n | CER | median CER | pages CER>50% | WER | field acc | Kannada CER | row layout | latency s | $/page |
|---|---|---|---|---|---|---|---|---|---|---|
| gflash | 50 | 53.7% | 24.8% | 40.0% | 109.3% | 83.5% | - | 71.8% | 15.5 | 0.0150 |
| opus | 50 | 8.8% | 3.4% | 2.0% | 13.8% | 92.8% | - | 88.8% | 6.2 | 0.0295 |
| sonnet | 50 | 14.4% | 12.1% | 6.0% | 21.3% | 94.1% | - | 78.4% | 4.5 | 0.0171 |
| qwen3vl | 50 | 28.9% | 25.6% | 20.0% | 46.8% | 76.4% | - | 37.4% | 8.9 | 0.0020 |

### kannada

| engine | n | CER | median CER | pages CER>50% | WER | field acc | Kannada CER | row layout | latency s | $/page |
|---|---|---|---|---|---|---|---|---|---|---|
| gflash | 20 | 15.8% | 6.3% | 10.0% | 22.4% | 80.5% | 48.9% | 77.4% | 9.9 | 0.0089 |
| opus | 20 | 4.5% | 0.8% | 0.0% | 6.8% | 90.2% | 5.8% | 87.4% | 18.0 | 0.0757 |
| sonnet | 20 | 6.7% | 3.8% | 0.0% | 9.0% | 87.8% | 8.8% | 91.1% | 13.2 | 0.0474 |
| qwen3vl | 18 | 36.6% | 31.0% | 27.8% | 48.9% | 62.9% | 67.9% | 44.5% | 27.8 | 0.0046 |

### outside_reports

| engine | n | CER | median CER | pages CER>50% | WER | field acc | Kannada CER | row layout | latency s | $/page |
|---|---|---|---|---|---|---|---|---|---|---|
| gflash | 20 | 12.0% | 2.2% | 15.0% | 18.4% | 81.0% | - | 99.2% | 8.0 | 0.0070 |
| opus | 20 | 1.8% | 0.7% | 0.0% | 2.5% | 81.0% | - | 100.0% | 5.6 | 0.0282 |
| sonnet | 20 | 9.9% | 1.0% | 5.0% | 12.9% | 81.0% | - | 99.9% | 3.8 | 0.0162 |
| qwen3vl | 20 | 16.2% | 3.3% | 15.0% | 26.7% | 81.0% | - | 91.5% | 11.1 | 0.0020 |

### poor_scans

| engine | n | CER | median CER | pages CER>50% | WER | field acc | Kannada CER | row layout | latency s | $/page |
|---|---|---|---|---|---|---|---|---|---|---|
| gflash | 30 | 117.7% | 6.7% | 3.3% | 203.1% | 92.9% | 1.6% | 100.0% | 6.2 | 0.0052 |
| opus | 30 | 20.2% | 0.0% | 3.3% | 20.2% | 89.3% | 0.0% | 100.0% | 3.5 | 0.0183 |
| sonnet | 30 | 6.5% | 3.7% | 0.0% | 8.8% | 89.3% | 0.8% | 100.0% | 2.3 | 0.0106 |
| qwen3vl | 30 | 15.3% | 7.7% | 0.0% | 23.6% | 71.4% | 31.1% | 100.0% | 2.1 | 0.0013 |

### printed_filled

| engine | n | CER | median CER | pages CER>50% | WER | field acc | Kannada CER | row layout | latency s | $/page |
|---|---|---|---|---|---|---|---|---|---|---|
| gflash | 50 | 14.1% | 6.0% | 6.0% | 15.5% | 92.2% | 3.6% | 86.5% | 10.4 | 0.0088 |
| opus | 50 | 2.5% | 0.4% | 0.0% | 3.1% | 98.0% | 0.0% | 96.8% | 8.1 | 0.0367 |
| sonnet | 50 | 3.2% | 0.8% | 0.0% | 3.9% | 97.5% | 27.2% | 94.7% | 5.6 | 0.0216 |
| qwen3vl | 50 | 12.4% | 7.4% | 4.0% | 17.9% | 88.7% | 70.7% | 80.1% | 8.6 | 0.0026 |

### tables

| engine | n | CER | median CER | pages CER>50% | WER | field acc | Kannada CER | row layout | latency s | $/page |
|---|---|---|---|---|---|---|---|---|---|---|
| gflash | 30 | 68.0% | 62.6% | 63.3% | 118.8% | 90.9% | - | 64.7% | 14.2 | 0.0133 |
| opus | 30 | 27.1% | 6.8% | 13.3% | 60.1% | 98.8% | - | 94.7% | 9.7 | 0.0415 |
| sonnet | 30 | 15.3% | 6.8% | 3.3% | 21.0% | 97.5% | - | 77.8% | 5.7 | 0.0207 |
| qwen3vl | 25 | 45.1% | 38.6% | 28.0% | 56.7% | 77.0% | - | 49.5% | 14.5 | 0.0028 |

## Does OCR text help the classifier?
Gemini 3.5 Flash catalogue classifier on the 200 pages, with and without Opus OCR text in the prompt, scored against final_labels (not independent: some labels came from vision models). Blind key overlap is only 2 pages, so it cannot be scored.
- without text: 90.5%
- with text: 87.0% (0 pages fixed, 7 broken)

## Recommendation
Best reader of this set is Opus 5.5 (lowest median CER, best Kannada, tables and layout), but the reference favours it. Sonnet 5.5 is close on printed and field accuracy and 40% cheaper but weaker on Kannada. Gemini Flash and Qwen3-VL are not competitive as full-page readers. Adding OCR text to the Flash classifier did not help, so do not do it. Settle Document AI before choosing, since it is the production baseline.
