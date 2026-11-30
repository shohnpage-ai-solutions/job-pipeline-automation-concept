# The scoring rubric, and why it is built this way

The rubric lives in [rubric.json](../rubric.json). All numbers are made up for the demo. The reasoning is what matters.

## The five parts

| Part | Weight | How it scores (0 to 1) |
|---|---|---|
| Title fit | 30 | 1 if the title contains a target title, 0.5 if it shares a word, otherwise 0 |
| Skills | 25 | The share of the listing's skills that the profile has |
| Pay | 20 | Stated top pay divided by the pay floor, capped at 1. Not stated scores 0.5 |
| Location | 15 | 1 if remote work is allowed and the listing is remote, or the city matches, otherwise 0 |
| Seniority | 10 | 1 for the same level, 0.5 for one level away, otherwise 0 |

The score is the weighted sum out of 100. Each red-flag phrase takes 10 points off. A score of 90 or more is class **A**, 65 or more is **B**, and anything lower is **C**.

## Why it is built this way

- **Every score can be explained.** The output shows each part, so a person can see why a listing ranked where it did and disagree with it. A single opaque number would hide mistakes.
- **Unknown is neutral, not zero.** A listing that does not state pay is scored 0.5 and marked "check by hand". Scoring it zero would quietly bury good roles, and scoring it one would reward hiding the pay.
- **A red flag caps the class at C.** Phrases such as "commission only" or "unpaid trial" can be offset by an otherwise strong match, which is why a points penalty alone is not enough. The cap means a risky listing can never reach the drafting step on score alone.
- **Weights add up to 100 and sit in a file.** Changing what matters is a one-line edit, and a test checks that the weights still total 100.
- **The thresholds are chosen to spread results.** If almost everything lands in class A, the ranking tells you nothing. The sample data is checked to land in all three classes.
- **Limits are part of the rubric.** The maximum number of drafts and sends per run sits next to the weights, so the controls are visible and easy to change.

## A note on the sample profile

The made-up candidate prefers local work, so remote roles in other cities get no location credit. That is why some strong remote listings rank in class B in the demo. It is a setting in the profile file, not a rule of the rubric.

## What the rubric does not do

It does not judge whether a company is a good place to work, and it does not read between the lines of a listing. It narrows a long list to a short one so that a person spends their time on the best matches. Decisions stay with that person.

## Adapting it

1. Replace the sample profile and listings with your own, kept out of any public repository.
2. Change the weights to match what you care about, keeping the total at 100.
3. Run `python3 pipeline.py score` and check that the top of the list looks right to you. If it does not, change the rubric, not the result.
