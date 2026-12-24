# Measurements behind the NEWFLOW design

Throwaway scripts that produced the numbers in the design document. They are evidence, not code of the kit. They ran on Python 3.12 and need only its standard library (SQLite with FTS5); the filter script also calls `git`. ECC means a checkout of `affaan-m/ECC`.

| Script | Question | Result on 2026-12-23 |
|---|---|---|
| `catalog_search.py <ECC>` | Can a local search replace the full ECC catalog in context? | New queries: right entry in the top 3 for 19 of 20. Queries used for tuning: 20 of 20 in the top 5. 5 to 15 ms and about 170 tokens per lookup. |
| `russian_keywords.py` | Does a Russian question find an English note? | 21 of 24 with Russian keywords in the note, 6 of 24 without. Notes and questions share an author, so treat this as a comparison only. |
| `hard_vault.py blind_notes.json blind_questions.json <ECC> <vault size> <plain or siblings>` | How accurate is recall in a vault that looks real, and who should word the query? | See the table below. |
| `no_match.py blind_notes.json blind_questions.json` | Can a hint on every message stay silent when no note is relevant? | No. At 1,000 notes and no cutoff, 22 of 30 ordinary requests got a useless note. The cutoff that brought this to 0 of 30 kept only 18 of 50 right notes. |
| `error_signature.py blind_notes.json blind_questions.json` | Can a failed command bring the right lesson and stay silent otherwise? | Yes, when the recorded error is looked up inside the output and at least 70% of its words stand close together: right note 10 of 10, unrelated failures 0 of 30. With 320 notes about 8 everyday errors, unrelated failures brought a note in 6 of 30 cases; the "more than 3 notes need a file match" rule turned that into 9 of 10 and 0 of 30. With 10,010 recorded errors and a 5,000-line output: 8 to 644 ms. |
| `update_filter.py <ECC with release tags> <unpacked release>` | Would the update filter stop real releases, and what does it miss? | It found something in 1 of 16 releases (v1.8.0, which tells the reader to pipe a third-party installer into a shell) and nothing in the whole 2.2.3 copy (869 files). The first rules caught 5 of 5 obvious attacks and 0 of 10 from a second list; rules added after that list catch 8 of 10. |
| `hook_speed.py` | What does one hook call cost, start-up included? | On this PC, loaded by other projects (about 60% CPU): median 160 to 260 ms, single calls up to 3.8 s, so a hint needs a time limit. In a quieter moment the same call took 112 ms, 149 ms at most. |
| `blind_recall.py blind_notes.json blind_questions.json` | First version of the recall test. | 95%, 90% and 88% at 30, 1,000 and 10,000 notes. Its extra notes are too simple and flatter the score: use `hard_vault.py`. |

The unreleased ECC main branch (commit 88e768f) has one harmless match: a skill that quotes "ignore previous instructions" as an example of an attack. This is why the filter holds back one skill and not the whole release.

## Recall accuracy

Right note in the top 3, share of 60 questions. "Siblings" means that each of the 30 hand-written notes also has 3 notes about the same trouble with another cause.

| Query | 1,000 notes | 1,000 with siblings | 10,000 with siblings |
|---|---|---|---|
| Owner's words only | 82% | 75% | 73% |
| Small model that saw only the `AGENTS.md` line | 92% | 88% | 87% |
| Same, with the owner's words added by us | 94% | 90% | not run |
| Owner's words + English by a small model that was told how notes look | 97% | 94% | 90% |
| Same, medium model | 100% | 99% | not run |

The small model was Claude Haiku, the medium one Claude Sonnet. Notes, questions, siblings and queries come from different agents that did not see each other's texts, except that the sibling writers saw the notes.

## The finished kit, 2026-12-24

Measured with the real commands on new sets: questions, notes and failures were written by agents that saw neither the code nor its results, and the developers never got them.

| What | Result | Norm |
|---|---|---|
| Question to the memory, 1,000 notes with siblings, worded by a small model | 93% in the first three, 77% first | 80% in the first three |
| Failed command with a recorded lesson | right lesson for 32 of 40 | 32 of 40 |
| Unrelated failure | a lesson for nothing in 4 of 40, one of them the same message about another name | 2 of 40, **not reached** |
| Question to the catalog | right entry in the first five for 38 of 40 | 36 of 40 |
| Time of a search with 1,000 notes | 17 ms, slowest 258 ms | |

The same trouble in the words of another program is what the error lookup still misses.

## Search settings that worked

The first and the third are still those of the kit. The catalog and the error lookup were rebuilt afterwards, with sets of their own: see `catalog/index.py` and `brain/errors.py`.


- Search each word separately and add the BM25 scores, then multiply by the number of words that matched. A note that covers more of the request wins over one that matches a single rare word.
- Catalog weights: name 10, description 5, body 1. Kind factors: agent 1.25, skill 1.0, command 0.6, rule 0.5.
- Recall weights: title 5, symptom 4, error 6, cause 1, fix 1, Russian sentence 6, keywords 6. Russian words are cut to a stem of at most 7 letters.
- Error lookup: drop paths, addresses and plain numbers before comparing; keep codes such as 413. Read the last 300 lines of the output. Index only the rarest words of each recorded error (30% of them plus one): with a 70% match at least one is always present.

## Limits

- Token counts are estimates (characters divided by 4, or by 3.5 for mixed text).
- Only 30 notes and 90 siblings were written one by one; the rest are generated. They describe well-known web bugs, which a model guesses easily, so rare bugs will score lower.
- The 30 unrelated failures and both attack lists were written by the author of the rules.
- The blind set has been looked at, so acceptance needs a new one.
