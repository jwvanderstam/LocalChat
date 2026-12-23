# Measure and improve answers

How to find out whether LocalChat answers questions about your own documents correctly, and
which change makes it better. `scripts/eval_answers.py` does the measuring. It needs the
database and the Ollama the application uses (`PG_*`, `OLLAMA_BASE_URL`), and everything runs on
your own machine unless you decide otherwise in [step 4](#4-use-a-judge-outside-your-machine).

Use a throwaway database, because `--ingest` adds the documents to whatever `PG_*` names, and run
`alembic upgrade head` on it first. Keep the files the script writes next to your documents. They
quote them, so the script refuses to write inside the repository.

## 1. Make a test set

```bash
python scripts/eval_answers.py draft --corpus ~/docs --out ~/eval/cases.json
```

Open the file in `scripts/eval_review.html`, a page that works offline, and accept, correct or
reject each case. A case is a question, a reference answer, and the sentence that proves it.

## 2. Measure

```bash
python scripts/eval_answers.py run --corpus ~/docs --cases ~/eval/cases.json \
  --ingest --model qwen2.5:14b --out ~/eval/before.json
```

Read the numbers in this order, because each limits the next:

| Number | Asks | If it is low |
|---|---|---|
| `proof_recall` | Did the passage with the answer reach the model? | Improve search. No judge is involved, and `--retrieval-only` measures it in minutes |
| `answer_correct` | Does the answer match the reference? | Search is fine: try a larger answer model or another prompt |
| `faithfulness` | Is every claim supported by the passages? | The model adds things: same remedies |

Change one thing, run again on the same cases, and compare. A difference of one or two questions
is noise.

## 3. Check the judge

A judge model gives the last two grades, and it can be wrong. Grade a sample yourself, without
seeing the judge's verdicts, and compare:

```bash
python scripts/eval_answers.py calibrate --results ~/eval/before.json \
  --cases ~/eval/cases.json --dims correct --out ~/eval/sheet.json
# grade sheet.json in scripts/eval_review.html, then:
python scripts/eval_answers.py calibrate --results ~/eval/before.json --score ~/eval/sheet.json
```

`exact` is how often the judge agrees with you, and `judge_bias` how far it is too lenient (+) or
too strict (−). To try another judge, grade the same answers again and score them against the
same sheet:

```bash
python scripts/eval_answers.py rejudge --results ~/eval/before.json --cases ~/eval/cases.json \
  --judge-model <a larger model in your Ollama> --out ~/eval/rejudged.json
python scripts/eval_answers.py calibrate --results ~/eval/rejudged.json --score ~/eval/sheet.json
```

A judge may be slow, since nobody waits for it, so a model too large for the graphics card can
still do this job from ordinary memory. In Docker, raise `OLLAMA_MEM_LIMIT` to fit it.

## 4. Use a judge outside your machine

Do this only when no model you can run agrees with you often enough. A better judge does not
improve an answer. It makes the measurement you steer by more reliable.

```bash
python scripts/eval_answers.py rejudge --results ~/eval/before.json --cases ~/eval/cases.json \
  --judge-url https://api.example.eu/v1 --judge-model <their model> --out ~/eval/outside.json
```

`--judge-url` takes the base address of any service with an OpenAI-compatible API. The command
shows how much it would send, to whom, and the first message in full. Nothing leaves until you
type the API key, and pressing Enter stops it. The key is not saved.

| Leaves your machine | Stays |
|---|---|
| The question, the reference answer and the model's answer, for every accepted case | The documents, and the passages the search found |

- **Those three texts come from your documents.** They can hold names, amounts and file names.
  If the documents are confidential, reject the sensitive cases first, or use a public test set.
- **`faithfulness` is left out.** Grading it needs the passages.
- **The result names the judge and its host,** and `check` refuses to compare it with a baseline
  that another judge graded.
- **Only `rejudge` can do this.** `draft`, `run` and LocalChat itself have no such option.

Where the text goes is your choice, and it decides how sovereign this is. Before you use a
service, check its retention, its training policy, and whose law it falls under. For example,
[Scaleway's policy](https://github.com/scaleway/docs-content/blob/main/pages/generative-apis/security/data-privacy.mdx)
says that it hosts in Europe, does not train on prompts, and keeps their content only to
investigate a failing or abusive request, for up to two weeks.

## Why a model in Ollama stays local

Ollama can pass a request on to its own servers when a model's tag ends in `cloud`. LocalChat's
Docker setup switches that off with `OLLAMA_NO_CLOUD`, for the chat as well. The script also
refuses such a tag, but it cannot recognise a cloud model you renamed. If you run Ollama outside
Docker, set `OLLAMA_NO_CLOUD=1` there too.
