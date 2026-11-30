# job-pipeline-automation-concept

A worked example of an AI-assisted tracking pipeline with scoring and human approval, using made-up data.

**Who this is for:** project managers, team leads and anyone curious how to let automation do the sorting while a person keeps the decisions. You can read it without coding, and run it with one command.

## The problem

Anyone tracking a long list of opportunities, whether jobs, leads or vendor bids, runs into the same three problems. The list is too long to read carefully. Judging each item the same way every time is tiring. And the moment a message is sent on your behalf, a mistake cannot be taken back.

This project shows a pattern that handles all three. A **scoring step** ranks the list by a rubric you can read. A **drafting step** prepares a reply for the best matches. A **person approves each message** before anything leaves, and **every action is recorded** in a log that shows if it has been altered (see the limits below).

## How the flow works

![Job pipeline flow diagram](diagrams/pipeline-flow.png)

The purple box marked **HUMAN APPROVAL** is the point of the design. Everything before it is automatic and cheap to redo. Everything after it is allowed only for drafts that have a recorded approval from a person whose name was entered. Limits cap how many drafts and sends happen in one run, not in a day.

## Run it yourself

You need Python 3 (tested with 3.14). There is nothing to install, no account to create and no key to enter.

```
python3 pipeline.py demo
```

The demo scores twelve made-up listings, drafts replies for the best five, plays a simulated reviewer who approves four and rejects one, tries to send the rejected one and is refused, "sends" the approved ones into a local folder (three of the four, because the send limit is three), and checks the audit log. Nothing leaves your computer.

You can also take the steps one at a time:

```
python3 pipeline.py score
python3 pipeline.py draft
python3 pipeline.py approve L-001 --by "Your Name"
python3 pipeline.py send
python3 pipeline.py log --verify
```

To run the tests (they use a temporary folder and clean up after themselves):

```
python3 -m unittest discover -s tests
```

## The scoring rubric

Five weighted parts add up to a score out of 100: title fit, skills, pay, location and seniority. Listings with a red-flag phrase are capped at the lowest class. Unknown pay is scored as neutral and flagged for a person to check, never silently treated as zero.

The rubric is in [rubric.json](rubric.json), and [docs/scoring-rubric.md](docs/scoring-rubric.md) explains each choice and why it was made.

## What is in this repo

| Path | What it is |
|---|---|
| [pipeline.py](pipeline.py) | The whole pipeline in one readable file, standard library only |
| [rubric.json](rubric.json) | The made-up weights, thresholds and limits |
| [data/](data) | Twelve invented listings and one invented candidate |
| [tests/](tests) | 32 tests, including ones that inject a fault to prove a guardrail can fail |
| [docs/scoring-rubric.md](docs/scoring-rubric.md) | The rubric and the reasoning behind it |
| [examples/sheet-automation/](examples/sheet-automation) | A short spreadsheet script that flags stale rows (illustration, not run by the tests) |
| [diagrams/](diagrams) | The flow diagram and its source file |
| [tools/](tools) | The script that redraws the diagram. It needs Python 3, Google Chrome and the Pillow library, and is optional for running the demo |

## The guardrails, and how each is tested

| Guardrail | What it does | Test |
|---|---|---|
| Approval gate | An unapproved draft cannot be sent, and the refusal is logged. A send also needs a matching approval in the audit log, so editing the saved state alone is not enough | Tries to send before approval, then flips a rejected draft to approved in the state file and expects a refusal, then approves properly and expects success |
| Named decision | A decision needs a name entered and cannot be changed afterwards | Tries a blank name and a second decision |
| Limits | Caps drafts and sends per run (not per day) | Sets each limit to 1 and counts |
| Red-flag cap | A risky listing cannot rank above the lowest class | Adds a red-flag phrase to the best listing and expects it to drop |
| Tamper-evident log | Each log line carries the hash of the line before it, and a separate head file records the entry count and the last line's hash | Edits a middle line, deletes a line, cuts off the end, edits the last line, deletes the head file and writes garbage into a line, and expects each to be reported |
| Safe cleanup | `reset` and `demo` refuse to delete a folder that holds files the program did not create | Puts a foreign file in the output folder and expects the folder to survive |
| No network | The source imports no networking modules | Reads the imports and compares them to an allowed list |

### What these guardrails do not promise

- **They are a workflow guard, not a security boundary.** The saved state, the log and the head file are plain files in one folder. Someone who can write to that folder can rewrite all three. For stronger protection, keep a copy of the head file somewhere the program cannot write.
- **A name is entered, not verified.** The demo accepts any non-blank name. It does not check who the person is.
- **Limits are per run.** Running the draft step again drafts more.
- **No network means no networking imports.** The test reads the source's imports. It does not stop other ways a program could reach out.

## The drafting step is a stand-in

The drafting function here is rule based so the demo needs no keys. It is the one place an AI model would plug in. Whatever fills that slot should see only the listing and the profile, and its output should go to the approval queue, never straight to a recipient.

## What was left out on purpose

This is a concept repository. It deliberately contains no real job listings, no employer or contact names, no personal profile, no application documents, no references, no message history, no spreadsheet exports, no account details and no keys. The listings, the company names and the candidate are all invented. If you adapt it for real use, keep your own data in a private place that is never committed.

## Roadmap

- [x] Score and rank listings with an explainable rubric
- [x] Draft replies for the best matches within a limit
- [x] Require a named person's approval before anything is sent
- [x] Keep a tamper-evident audit log
- [x] Test each guardrail listed above, including faults that must be caught
- [ ] Plug in a real AI drafting step behind the same approval gate
- [ ] Add a weekly report of approvals, rejections and the edit rate
- [ ] Let the reviewer edit a draft before approving it
- [ ] Add a second reviewer for higher-risk messages

## About the data

All example data in this repo is made up. Nothing here comes from a real client, employer or person.

## Contact

Shohn Page, shohn.projectmanager@gmail.com

## License

MIT. See [LICENSE](LICENSE).
