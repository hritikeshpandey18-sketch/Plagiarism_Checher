# plagcheck

Check **anything** for plagiarism: essays, PDFs, Word files, slides, spreadsheets, e-books,
source code and images. Check a single file against the **internet**, against your own
sources, or against a growing private library. Files are processed on your own computer, and
no account is needed.

| What you give it | What it finds |
|---|---|
| **Documents**: PDF, Word, PowerPoint, Excel, OpenDocument, RTF, EPUB, HTML, text, Markdown, LaTeX, CSV… | copied text, near-verbatim edits, light rewording, invisible-character and look-alike-letter tricks |
| **Source code**: Python, Java, C/C++, C#, JavaScript/TypeScript, Go, Rust, PHP, SQL, notebooks and 40+ more | copied code even after **renaming variables**, rewriting comments or reformatting |
| **Images**: PNG, JPEG, GIF, BMP, WebP, TIFF | copies that were **resized, recompressed, recoloured, greyscaled, mirrored, rotated (any angle), cropped or pasted into another picture**, with the matching region outlined |
| **Images inside documents** | a copied figure or photo inside a PDF, Word report or slide deck |
| **Scanned PDFs and screenshots** | text read with OCR, then checked like any other text |

## Install

Requires Python 3.11 or newer.

```bash
cd plagiarism-checker
python -m venv .venv
.venv\Scripts\activate              # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -e ".[ocr]"             # drop [ocr] if you don't need text read from images
```

## Checking one file against the internet

Like commercial checkers, plagcheck can find the sources itself. It picks about 12
distinctive phrases from the document and searches for them as exact phrases. It then
downloads the pages and PDFs that come back and compares them with the document, linking
each matching source in the report.

| Search service | Covers | Setup |
|---|---|---|
| OpenAlex | about 250 million academic papers (full text when open access, otherwise abstracts) | none, always on |
| Wikipedia | English Wikipedia, article text through the official API | a contact email (Wikimedia requires automated tools to identify themselves); set it in Settings or `PLAGCHECK_CONTACT` |
| Tavily | the whole web (returns page text) | free key, no card, from [tavily.com](https://tavily.com) (about 1,000 searches a month) |
| SerpApi | Google's results | free key, no card, from [serpapi.com](https://serpapi.com) (about 250 searches a month) |
| Brave Search API | the whole web | key from [brave.com/search/api](https://brave.com/search/api/) (credit card required; monthly free credit) |
| Google Custom Search | the whole web | existing keys only: closed to new customers, ends 1 January 2027 |

Paste keys into the web app's **Settings** tab, or set `TAVILY_API_KEY`, `SERPAPI_API_KEY`,
`BRAVE_API_KEY`, or `GOOGLE_API_KEY` plus `GOOGLE_CSE_ID`, for the command line. Without a
web key, every result says that websites were not searched: a 0% then means "not found in
academic papers or your library", not "original". Internet search sends those short phrases to the
search services; the document itself is never uploaded. A check takes about 30 seconds.
Pictures are not searched online, because there is no free reverse-image search API.

```bash
plagcheck check essay.docx --web
```

## How it learns

- **Within a check:** after the first search, the parts of the document that no page explains
  yet are searched again. This finds the second and third source of a patchwork of copied
  passages.
- **Across checks:** web pages that matched are saved to your library, so later checks find
  them instantly and offline. Checked files are added to the library by default, so a later
  copy of an earlier submission is caught. Searched phrases are cached for 7 days.
- **From you:** click **Not plagiarism** on any match in a report (common phrases, cited or
  permitted material). That text is ignored in every later check. Review the list, or undo it,
  in Settings.

OpenAlex's keyless use shares one small daily budget with everyone on your network. If the
report says the budget is used up, add a free OpenAlex key in Settings or wait until midnight
UTC.

## The web app

```bash
plagcheck serve        # or: npm run dev   (same thing; no Node packages are needed)
```

If it is already running, this just opens it in the browser. This opens `http://127.0.0.1:8765` in your browser. The first page is the **Plagiarism
checker**: type, paste or upload text and click *Scan for plagiarism*. No sources are needed.
The checker finds candidate sources on the internet and in your library, then shows:

- the plagiarism percentage and how unique the text is
- every source, with a link and its share of the text
- each copied or reworded sentence highlighted in your text, in the colour of its source;
  click one to see what the source says
- writing checks: grammar, spelling, punctuation, conciseness (wordy phrases, passive voice)
  and readability (Flesch reading ease, long sentences). Click a row to underline those issues.

The other tabs:

- **Files & images**: drop a file (or paste text or code). With *Search the internet* ticked,
  that is all you need. You can also add your own sources or whole folders, and search your
  library.
- **Compare two**: any two files, even of different types (a photo and a slide deck that
  contains it).
- **Batch**: drop a class's submissions and every file is compared with every other. Text that
  most files share, such as the assignment question, is ignored automatically.
- **Library**: your private, growing collection of past submissions, papers, code and images.
  Every check can search it.
- **Reports**: every report you have run, saved, to reopen, download or delete.
- **Accuracy**: the measured detection accuracy (see below), and a button to re-run it.
- **Settings**: search keys for whole-web search, and the contact email that turns on Wikipedia.

The server only listens on this computer. Uploaded files are deleted after each check. The
library and reports are kept in `~/.plagcheck` (change it with `--data DIR`).

## Deploy to Vercel

The repository is ready for Vercel (`vercel.json`, `api/index.py`, `requirements.txt`):

1. On [vercel.com/new](https://vercel.com/new), import this GitHub repository. Keep the
   default settings and click **Deploy**.
2. Optional, under *Settings → Environment Variables*: `TAVILY_API_KEY` or `SERPAPI_API_KEY`
   (free) for whole-web search, `PLAGCHECK_CONTACT` (an email) for Wikipedia, and
   `OPENALEX_API_KEY`. Redeploy after adding them.

How the hosted version differs from running it on your computer:

- Each scan runs inside one request, with shorter search budgets (about a minute in all).
  `vercel.json` allows 300 seconds, which needs Vercel's Fluid compute (on by default for
  new projects). On an older Hobby project limited to 60 seconds, lower `maxDuration` to 60.
- Storage is temporary: the library, saved reports and the Settings page do not persist
  between requests. Configure search with environment variables instead.
- Anyone with the URL can use it, and their scans spend your search-API quota.

## Command line

```bash
python samples/make_samples.py      # build the demo files first

plagcheck check samples/essay.docx --against samples/sources --open
plagcheck check samples/images/suspect/poster.jpg --against samples/images/originals --open
plagcheck check samples/report_with_figures.docx --against samples/sources samples/images/originals
plagcheck cross samples/code --open
plagcheck cross samples/submissions --template samples/assignment_question.txt
```

```bash
plagcheck check thesis.pdf --against references/ related_paper.docx   # files and/or folders
plagcheck compare draft_v1.docx draft_v2.docx                          # two files
plagcheck cross submissions/ --template starter_code.py                # every file vs every other
plagcheck corpus add library.db past_submissions/ photos/              # build a library
plagcheck check new_submission.pdf --corpus library.db                 # check against it
plagcheck corpus list library.db
plagcheck formats                                                      # everything supported
```

Useful options (all commands):

| Option | Effect |
|---|---|
| `--min-words N` | shortest passage to report (default 8; for code, 4×N tokens) |
| `--template FILE...` | assignment text or starter code to ignore wherever it appears |
| `--include-quotes`, `--include-references` | count quoted text and the bibliography |
| `--no-paraphrase` | verbatim and near-verbatim only |
| `--no-rewrite` | skip the sentence-level search for heavily reworded text |
| `--no-images` | skip image comparison |
| `--ocr` / `--no-ocr` | OCR every image and scan, sources too / never OCR. By default only the checked file is OCR'd. |
| `--html FILE`, `--no-html`, `--json FILE`, `--open` | report outputs |
| `--web` | (check) also search the internet for sources |
| `--fail-above PCT` | exit with code 3 when similarity ≥ PCT, for scripts and LMS pipelines |

## Accuracy, measured

Run `plagcheck benchmark`, or open the web app's **Accuracy** tab. It checks the public
[Clough & Stevenson corpus](https://link.springer.com/article/10.1007/s10579-009-9112-1)
of plagiarised short answers. That is 95 answers to five computer-science questions, each
labelled by how it was written from a Wikipedia article. The corpus is downloaded once and
checked against a pinned SHA-256. Every individual score is listed, so you can check the
results yourself.

Results with the default settings:

| Written as | Answers | Mean score | Lowest | Highest |
|---|---|---|---|---|
| copy-paste | 19 | 68.7% | 0.0%* | 100% |
| light edit | 19 | 72.4% | 12.0% | 100% |
| heavy rewrite | 19 | 53.8% | 9.2% | 98.3% |
| written independently | 38 | 0.3% | 0.0% | 12.1% |

- **Ranking:** ROC AUC 0.981 between plagiarised and independent answers.
- **At the 15% "moderate" level:** precision 100%, recall 93.0%, F1 0.964. None of the 38
  independent answers was flagged.
- **Source tracing:** the right article was named for all 55 detected copies.
- **Disguised copies:** 35 of 35 caught. The disguises are shuffled sentences, look-alike
  Cyrillic letters, invisible characters, deleted words and swapped synonyms. For
  half-copied texts, the score matched the true copied share within 10 points.

\* Two copy-paste answers score 0%. Their writers copied pages that are not among the five
articles: the Wikipedia article on information retrieval, and a different PageRank text.
The independent answer that scores 12% rewords one sentence of its article.

A separate stress test checked the 38 independent answers against their article, about 40
same-topic paper abstracts from OpenAlex, and a 40,000-word novel. None reached 15%, and the
mean was 0.9%.

`plagcheck benchmark --no-rewrite` shows the contribution of the sentence-level tier (see
*How it works*). Without it, the heavy-rewrite mean drops to 25.6%, recall to 77.2% and AUC
to 0.964. Its thresholds were tuned on this corpus, so treat these figures as an upper
bound for text it has not seen.

## Reading the results

The **similarity index** is the share of the document's checked words (or code tokens) that
match a source. Each word is credited to one source only, so the source percentages add up to
the total. For a document with images, the headline is the higher of this and the share of
its images found elsewhere. For a picture, it is the confidence of the best match.

| Score | Label | Typical meaning |
|---|---|---|
| 0% | none | nothing matched |
| under 15% | low | common phrases, short cited material |
| 15% to 40% | moderate | worth reading the highlighted passages |
| 40% and above | high | large parts match other sources |

Image matches have a verdict:

| Verdict | Meaning |
|---|---|
| identical | the same file, byte for byte |
| near-duplicate | the same picture, re-saved, resized, recoloured or greyscaled |
| transformed | mirrored or rotated by 90°/180°/270° |
| partial copy | a crop, a region pasted into another picture, or rotated by another angle. The report outlines the matching region in both images. |

**A score is not a verdict.** Matches can be properly cited material, licensed images,
standard definitions or text the student was given. Always look at the matches before drawing
conclusions. In batch results, a match shows that two files share material, not which one
copied the other.

## How it works

```
file ─► extract ─┬─ text ──► normalise ─► fingerprint ─► align ─► score ─┐
                 ├─ code ──► tokenise  ─► fingerprint ─► align ─► score ─┼─► HTML / JSON /
                 └─ images ► perceptual hashes + keypoints ─► verify ────┘   terminal / web
```

**Text.** Text is extracted with character offsets, so every match can be highlighted.
Zero-width characters and look-alike Cyrillic/Greek letters are removed and reported.
Documents are fingerprinted with word n-grams and *winnowing* (Schleimer, Wilkerson & Aiken
2003, the algorithm behind MOSS). Shared n-grams are extended into maximal runs, and runs a
few edited words apart are merged. The same alignment runs on stemmed content words to catch
light rewording.

**Rewritten sentences.** Heavy rewriting keeps the ideas and their order but changes the
wording, so few shared runs survive. A sentence-level tier matches each sentence to the
source sentence that best covers its distinctive words. Words are weighted by how rare they
are in this check, so topic words count little. The match must hold in both directions and
partly keep the word order. To rule out coincidence, a source needs at least two such
sentences in the same order as the document, or one very strong one. The bar also rises as
more source text is searched. These matches are labelled *rewritten sentences* in the report.

**Code.** Comments and layout are dropped. The exact view compares tokens as written. The
structural view replaces identifiers, strings and numbers with placeholders, so renaming
variables changes nothing. Code is compared with code; prose with prose.

**Images.** Every image is normalised to at most 640 px. Two detectors then run:

1. **Perceptual hashes** (pHash on the DCT, dHash on gradients) in all 8 orientations. These
   catch resized, recompressed, recoloured, mirrored and right-angle-rotated copies.
2. **ORB keypoints** aligned by a RANSAC similarity transform. These catch crops, regions
   pasted into other pictures and arbitrary rotations. Every feature match is then confirmed
   by warping one image onto the other and requiring a high normalised cross-correlation. This
   rejects coincidental keypoint alignments, so unrelated pictures do not match.

**Library.** The library is SQLite. It stores text fingerprints for documents, code
fingerprints for code, and a 640 px copy plus hashes for each image. A check finds candidates
by fingerprint, then aligns only those.

## Limitations

- **Internet coverage** depends on the search service. Without a key, only academic papers
  are searched. Paywalled pages, private essay banks and other students' past work (which
  commercial checkers license) cannot be reached. Add past submissions to your library to
  cover those.
- **Heavy paraphrase** is detected sentence by sentence (53.8% mean score on the benchmark's
  heavy rewrites), but a rewrite that also reorders and merges sentences can score low.
  **Translation and AI rewriting** with different vocabulary are not detected; that needs
  semantic models. This tool only reports matches it can show you side by side.
- **Images:** a completely redrawn picture or a different photo of the same scene is not a
  copy and is not flagged. Very small or blank images (under 48 px, or uniform) are ignored.
  When there are more than 2,500 image pairs (or more than 300 images in the library), crop
  detection is limited to the 40 closest candidates by hash.
- **OCR** quality depends on the scan. It is optional (`pip install rapidocr-onnxruntime`).
- Stemming and stopwords are tuned for English. Other languages still get exact and
  near-verbatim detection.

## Development

```bash
pip install -e ".[all]"
pytest              # 79 tests: formats, text, code, images, library, web app, internet search, OCR
```

```
plagcheck/
  extract.py      every file type to text + embedded images, with warnings
  normalize.py    word tokens with offsets, evasion-trick removal, stopwords, stemming
  codetok.py      source-code tokens: comments dropped, identifiers normalised
  fingerprint.py  rolling n-gram hashes and winnowing
  matcher.py      exclusions, seed-and-extend alignment, passage merging; code settings
  images.py       perceptual hashes, ORB + RANSAC + correlation check, image verdicts
  ocr.py          optional OCR (RapidOCR, runs locally)
  websearch.py    internet search for sources: phrase selection, search APIs, downloads
  engine.py       check / cross_check over text, code and images; scoring
  corpus.py       SQLite library of documents, code and images
  report.py       terminal, JSON and self-contained HTML reports
  cli.py          the `plagcheck` command
  web/            FastAPI app and its single-page front end (`plagcheck serve`)
samples/          demo essay, sources, submissions, code and image sets, and their generators
tests/
```
