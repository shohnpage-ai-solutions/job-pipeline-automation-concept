#!/usr/bin/env python3
"""Job pipeline concept: score listings, draft replies, require a person's approval, log everything.

Standard library only. No network, no accounts, no keys. All data is made up.

Commands:
  python3 pipeline.py demo            run the whole flow with a simulated reviewer
  python3 pipeline.py score           score and rank the sample listings
  python3 pipeline.py draft           draft replies for the top-ranked listings (within the limit)
  python3 pipeline.py approve ID --by NAME
  python3 pipeline.py reject ID --by NAME [--reason TEXT]
  python3 pipeline.py send            "send" approved drafts (writes text files, sends nothing)
  python3 pipeline.py log [--verify]  show the audit log, or check that it was not altered
  python3 pipeline.py reset           delete the output folder

Output goes to ./out, or to the folder named in the PIPELINE_OUT environment variable.
"""
import argparse, datetime, hashlib, json, os, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
LEVELS = ["junior", "mid", "senior"]


def out_dir():
    return os.environ.get("PIPELINE_OUT", os.path.join(HERE, "out"))


OWN_FILES = {"state.json", "audit.log", "audit.head", "outbox"}


def clear_out():
    """Deletes the output folder, but only if it holds nothing except files this program creates."""
    d = out_dir()
    if not os.path.isdir(d): return
    foreign = set(os.listdir(d)) - OWN_FILES
    if foreign: raise Refused(f"{d} holds files this program did not create ({sorted(foreign)[0]}), so it was not deleted")
    shutil.rmtree(d)


def load(path):
    with open(os.path.join(HERE, path)) as f:
        return json.load(f)


# ---------------------------------------------------------------- scoring

def score_listing(listing, profile, rubric):
    """Returns (score, class, parts, notes). Every point of the score can be explained."""
    w = rubric["weights"]
    notes, parts = [], {}

    title = listing["title"].lower()
    if any(t in title for t in profile["target_titles"]):
        parts["title_fit"] = 1.0
    elif any(word in title for t in profile["target_titles"] for word in t.split()):
        parts["title_fit"] = 0.5
    else:
        parts["title_fit"] = 0.0

    wanted = set(listing["skills"])
    parts["skills"] = len(wanted & set(profile["skills"])) / len(wanted) if wanted else 0.5

    pay = listing.get("pay_max_hourly")
    if pay is None:
        parts["pay"] = 0.5
        notes.append("pay not stated: scored neutral, check by hand")
    else:
        parts["pay"] = min(1.0, pay / profile["pay_floor_hourly"])

    if listing["remote"] and profile["remote_ok"]:
        parts["location"] = 1.0
    else:
        parts["location"] = 1.0 if listing["city"] in profile["cities"] else 0.0

    gap = abs(LEVELS.index(listing["level"]) - LEVELS.index(profile["level"]))
    parts["seniority"] = {0: 1.0, 1: 0.5}.get(gap, 0.0)

    total = sum(parts[k] * w[k] for k in w)
    text = (listing["description"] + " " + listing["title"]).lower()
    flags = [t for t in rubric["red_flag_terms"] if t in text]
    if flags:
        total -= rubric["red_flag_penalty_each"] * len(flags)
        notes.append("red flag: " + ", ".join(flags))
    total = max(0.0, min(100.0, total))

    cls = "A" if total >= rubric["classes"]["A"] else "B" if total >= rubric["classes"]["B"] else "C"
    if flags and cls != "C":
        cls = "C"; notes.append("red flag caps the class at C")
    return round(total, 1), cls, parts, notes


def rank(listings, profile, rubric):
    rows = []
    for l in listings:
        s, c, parts, notes = score_listing(l, profile, rubric)
        rows.append({"listing": l, "score": s, "class": c, "parts": parts, "notes": notes})
    return sorted(rows, key=lambda r: (-r["score"], r["listing"]["id"]))


# ---------------------------------------------------------------- the drafting step
# This is the one place an AI model would plug in. The stand-in below is rule based so the demo
# needs no keys. Whatever fills this slot sees only the listing and the profile, and its output
# goes to the approval queue, never straight to a recipient.

def rule_based_drafter(listing, profile):
    shared = [s for s in listing["skills"] if s in profile["skills"]]
    skills = ", ".join(shared) if shared else "the skills listed in my profile"
    return (f"Hello {listing['contact']},\n\n"
            f"I am interested in the {listing['title']} role at {listing['company']}. "
            f"My background includes {skills}, which matches what you describe.\n\n"
            f"I would welcome a short conversation about the role.\n\n{profile['name']}\n")


DRAFTER = rule_based_drafter


# ---------------------------------------------------------------- state and audit log

def state_path(): return os.path.join(out_dir(), "state.json")
def log_path(): return os.path.join(out_dir(), "audit.log")


def read_state():
    if not os.path.exists(state_path()): return {"drafts": {}}
    try:
        with open(state_path()) as f: return json.load(f)
    except ValueError: raise Refused("the state file is damaged, so nothing was changed")


def write_state(state):
    os.makedirs(out_dir(), exist_ok=True)
    with open(state_path(), "w") as f: json.dump(state, f, indent=1)


def _last_hash():
    if not os.path.exists(log_path()): return "start"
    last = None
    with open(log_path()) as f:
        for line in f:
            if line.strip(): last = line
    return hashlib.sha256(last.encode()).hexdigest() if last else "start"


def head_path(): return os.path.join(out_dir(), "audit.head")


def _line_hash(line): return hashlib.sha256(line.encode()).hexdigest()


def audit(actor, action, item="", detail=""):
    """Appends one line. Each line carries the hash of the line before it, so an edit breaks the chain.
    A small head file records the entry count and the last line's hash, so cutting off the end of the log,
    or editing its last line, is caught as well."""
    os.makedirs(out_dir(), exist_ok=True)
    entry = {"time": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
             "actor": actor, "action": action, "item": item, "detail": detail, "prev": _last_hash()}
    line = json.dumps(entry, sort_keys=True) + "\n"
    with open(log_path(), "a") as f: f.write(line)
    with open(log_path()) as f: count = sum(1 for l in f if l.strip())
    with open(head_path(), "w") as f: json.dump({"count": count, "hash": _line_hash(line)}, f)


def verify_log():
    """Returns (ok, message). Checks the hash chain, then checks the count and last line against the head file."""
    if not os.path.exists(log_path()): return False, "no log file"
    prev, n = "start", 0
    with open(log_path()) as f:
        for line in f:
            if not line.strip(): continue
            try: entry_prev = json.loads(line)["prev"]
            except (ValueError, KeyError, TypeError): return False, f"entry {n + 1} is not valid"
            if entry_prev != prev: return False, f"chain broken at entry {n + 1}"
            prev = _line_hash(line); n += 1
    if n == 0: return False, "log is empty"
    if not os.path.exists(head_path()): return False, "head file missing, so the end of the log cannot be checked"
    try:
        with open(head_path()) as f: head = json.load(f)
    except ValueError: return False, "head file is not valid"
    if head.get("count") != n: return False, f"log has {n} entries but the head file says {head.get('count')}"
    if head.get("hash") != prev: return False, "last entry does not match the head file"
    return True, f"{n} entries, chain intact (head matches)"


# ---------------------------------------------------------------- the steps

class Refused(Exception):
    """Raised when a guardrail stops an action."""


def step_draft(listings, profile, rubric):
    state, made = read_state(), []
    limit = rubric["limits"]["max_drafts_per_run"]
    for r in rank(listings, profile, rubric):
        l = r["listing"]
        if r["class"] == "C" or l["id"] in state["drafts"]: continue
        if len(made) >= limit:
            audit("system", "limit_reached", detail=f"max_drafts_per_run={limit}"); break
        state["drafts"][l["id"]] = {"id": l["id"], "company": l["company"], "title": l["title"], "class": r["class"],
                                    "score": r["score"], "text": DRAFTER(l, profile), "status": "pending", "by": "", "reason": ""}
        audit("system", "drafted", l["id"], f"class {r['class']}, score {r['score']}"); made.append(l["id"])
    write_state(state)
    return made


def step_decide(item, decision, by, reason=""):
    if not by.strip(): raise Refused("a named person must make the decision")
    state = read_state(); d = state["drafts"].get(item)
    if d is None: raise Refused(f"no draft {item}")
    if d["status"] != "pending": raise Refused(f"{item} is already {d['status']}")
    d["status"], d["by"], d["reason"] = decision, by, reason
    write_state(state); audit(by, decision, item, reason)


def logged_approval(item, by):
    """True only if the audit log holds an approval of this item by this person, with no later decision on it."""
    if not os.path.exists(log_path()): return False
    ok = False
    with open(log_path()) as f:
        for line in f:
            try: e = json.loads(line)
            except ValueError: return False
            if e.get("item") == item and e.get("action") in ("approved", "rejected"):
                ok = e["action"] == "approved" and e.get("actor") == by
    return ok


def step_send(rubric, only=None):
    state, sent = read_state(), []
    limit = rubric["limits"]["max_sends_per_run"]
    ids = [only] if only else sorted(state["drafts"])
    for i in ids:
        d = state["drafts"].get(i)
        if d is None: raise Refused(f"no draft {i}")
        if d["status"] != "approved":
            if only:
                audit("system", "refused_send", i, f"status is {d['status']}, not approved")
                raise Refused(f"{i} is {d['status']}: only approved drafts can be sent")
            continue
        if not logged_approval(i, d["by"]):
            audit("system", "refused_send", i, "the state file says approved but the log holds no matching approval")
            if only: raise Refused(f"{i}: no matching approval in the audit log")
            continue
        if len(sent) >= limit:
            audit("system", "limit_reached", detail=f"max_sends_per_run={limit}"); break
        os.makedirs(os.path.join(out_dir(), "outbox"), exist_ok=True)
        with open(os.path.join(out_dir(), "outbox", i + ".txt"), "w") as f:
            f.write("DEMO: nothing was actually sent.\n\n" + d["text"])
        d["status"] = "sent"; audit("system", "sent", i, f"approved by {d['by']}"); sent.append(i)
    write_state(state)
    return sent


# ---------------------------------------------------------------- command line

def table(rows):
    print(f"{'ID':<7}{'Class':<7}{'Score':<7}{'Company':<26}Title")
    for r in rows:
        l = r["listing"]
        print(f"{l['id']:<7}{r['class']:<7}{r['score']:<7}{l['company']:<26}{l['title']}" + (f"   [{'; '.join(r['notes'])}]" if r["notes"] else ""))


def demo(listings, profile, rubric):
    clear_out()
    print("1. SCORE every listing against the profile and rubric (all data here is made up)\n")
    table(rank(listings, profile, rubric))
    made = step_draft(listings, profile, rubric)
    print(f"\n2. DRAFT replies for the best matches, at most {rubric['limits']['max_drafts_per_run']} per run: {', '.join(made)}")
    print("   The drafter here is a rule-based stand-in for an AI model.\n")
    print("3. HUMAN APPROVAL. Nothing can be sent until a named person decides. (Simulated reviewer.)")
    for n, i in enumerate(made):
        if n < len(made) - 1:
            step_decide(i, "approved", "demo-reviewer"); print(f"   {i}: approved")
        else:
            step_decide(i, "rejected", "demo-reviewer", "tone too formal for this team"); print(f"   {i}: rejected (tone too formal for this team)")
    print("\n4. TRY TO SEND the rejected draft. The gate must refuse.")
    try: step_send(rubric, only=made[-1])
    except Refused as e: print(f"   REFUSED: {e}")
    sent = step_send(rubric)
    print(f"\n5. SEND approved drafts, at most {rubric['limits']['max_sends_per_run']} per run: {', '.join(sent) or 'none'}")
    print(f"   Files written to {os.path.join(out_dir(), 'outbox')}. Nothing left this computer.\n")
    ok, msg = verify_log()
    print(f"6. AUDIT LOG: {msg}. {'Every action above is recorded.' if ok else 'PROBLEM'}")
    print(f"   Read it with: python3 pipeline.py log")
    return 0 if ok else 1


def main(argv=None):
    p = argparse.ArgumentParser(description="Job pipeline concept (made-up data, no network).")
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in ("demo", "score", "draft", "send", "reset"): sub.add_parser(c)
    for c in ("approve", "reject"):
        s = sub.add_parser(c); s.add_argument("id"); s.add_argument("--by", required=True); s.add_argument("--reason", default="")
    lg = sub.add_parser("log"); lg.add_argument("--verify", action="store_true")
    a = p.parse_args(argv)

    listings = load("data/sample_listings.json")["listings"]; profile = load("data/sample_profile.json"); rubric = load("rubric.json")
    try:
        if a.cmd == "demo": return demo(listings, profile, rubric)
        if a.cmd == "score": table(rank(listings, profile, rubric))
        elif a.cmd == "draft": print("drafted:", ", ".join(step_draft(listings, profile, rubric)) or "none")
        elif a.cmd == "approve": step_decide(a.id, "approved", a.by, a.reason); print("approved", a.id)
        elif a.cmd == "reject": step_decide(a.id, "rejected", a.by, a.reason); print("rejected", a.id)
        elif a.cmd == "send": print("sent:", ", ".join(step_send(rubric)) or "none")
        elif a.cmd == "reset": clear_out(); print("output folder removed")
        elif a.cmd == "log":
            if a.verify:
                ok, msg = verify_log(); print(msg); return 0 if ok else 1
            print(open(log_path()).read() if os.path.exists(log_path()) else "no log yet")
    except Refused as e:
        print("REFUSED:", e, file=sys.stderr); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
