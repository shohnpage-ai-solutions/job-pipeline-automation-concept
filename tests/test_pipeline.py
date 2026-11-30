"""Tests for the job pipeline concept. Run with:  python3 -m unittest discover -s tests

Every test works in a throwaway folder that is deleted afterwards, and touches no network.
Guardrail tests inject their own fault (a tampered log, an unapproved send) so they are able to fail.
"""
import ast, contextlib, copy, io, json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import pipeline  # noqa: E402


def read(path):
    with open(path) as f:
        return f.read()


def data():
    return (pipeline.load("data/sample_listings.json")["listings"], pipeline.load("data/sample_profile.json"), pipeline.load("rubric.json"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["PIPELINE_OUT"] = self.tmp.name
        self.listings, self.profile, self.rubric = data()

    def tearDown(self):
        os.environ.pop("PIPELINE_OUT", None)
        self.tmp.cleanup()


class ScoringTests(Base):
    def test_scores_are_repeatable_and_explained(self):
        a = pipeline.rank(self.listings, self.profile, self.rubric)
        b = pipeline.rank(self.listings, self.profile, self.rubric)
        self.assertEqual([(r["listing"]["id"], r["score"]) for r in a], [(r["listing"]["id"], r["score"]) for r in b])
        self.assertEqual(set(a[0]["parts"]), set(self.rubric["weights"]))

    def test_weights_add_up_to_100(self):
        self.assertEqual(sum(self.rubric["weights"].values()), 100)

    def test_red_flag_lowers_the_score_and_is_named(self):
        quillon = next(l for l in self.listings if l["company"] == "Quillon Works")
        flagged = pipeline.score_listing(quillon, self.profile, self.rubric)
        clean = copy.deepcopy(quillon); clean["description"] = "A normal sales project role."
        plain = pipeline.score_listing(clean, self.profile, self.rubric)
        self.assertLess(flagged[0], plain[0])
        self.assertTrue(any("red flag" in n for n in flagged[3]))

    def test_a_red_flag_caps_even_a_perfect_match(self):
        """Fault injection: take the best listing and add a red-flag phrase. It must drop to class C."""
        best = pipeline.rank(self.listings, self.profile, self.rubric)[0]["listing"]
        self.assertEqual(pipeline.score_listing(best, self.profile, self.rubric)[1], "A")
        tainted = copy.deepcopy(best); tainted["description"] += " Commission only."
        self.assertEqual(pipeline.score_listing(tainted, self.profile, self.rubric)[1], "C")

    def test_unknown_pay_is_neutral_and_flagged_not_zero(self):
        northgate = next(l for l in self.listings if l["company"] == "Northgate Cooperative")
        _, _, parts, notes = pipeline.score_listing(northgate, self.profile, self.rubric)
        self.assertEqual(parts["pay"], 0.5)
        self.assertTrue(any("pay not stated" in n for n in notes))

    def test_the_sample_data_spreads_across_all_three_classes(self):
        classes = {r["class"] for r in pipeline.rank(self.listings, self.profile, self.rubric)}
        self.assertEqual(classes, {"A", "B", "C"})


class DraftTests(Base):
    def test_class_c_is_never_drafted(self):
        pipeline.step_draft(self.listings, self.profile, self.rubric)
        classes = {d["class"] for d in pipeline.read_state()["drafts"].values()}
        self.assertNotIn("C", classes)

    def test_draft_limit_is_enforced(self):
        rubric = copy.deepcopy(self.rubric); rubric["limits"]["max_drafts_per_run"] = 1
        self.assertEqual(len(pipeline.step_draft(self.listings, self.profile, rubric)), 1)

    def test_a_second_run_does_not_redraft_the_same_listing(self):
        first = pipeline.step_draft(self.listings, self.profile, self.rubric)
        self.assertTrue(first, "the first run must draft something, or this test proves nothing")
        second = pipeline.step_draft(self.listings, self.profile, self.rubric)
        self.assertEqual(set(first) & set(second), set())

    def test_drafts_start_pending(self):
        pipeline.step_draft(self.listings, self.profile, self.rubric)
        self.assertTrue(all(d["status"] == "pending" for d in pipeline.read_state()["drafts"].values()))


class ApprovalGateTests(Base):
    def drafted(self):
        return pipeline.step_draft(self.listings, self.profile, self.rubric)

    def test_unapproved_draft_cannot_be_sent(self):
        i = self.drafted()[0]
        with self.assertRaises(pipeline.Refused):
            pipeline.step_send(self.rubric, only=i)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "outbox", i + ".txt")))

    def test_approved_draft_can_be_sent_control(self):
        """The control for the test above: the same send succeeds once a person approves."""
        i = self.drafted()[0]
        pipeline.step_decide(i, "approved", "test-reviewer")
        self.assertEqual(pipeline.step_send(self.rubric, only=i), [i])
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "outbox", i + ".txt")))

    def test_editing_the_state_file_cannot_approve_a_draft(self):
        """Fault injection: flip a rejected draft to approved in the state file. The log has no approval, so it must not send."""
        ids = self.drafted()
        pipeline.step_decide(ids[0], "rejected", "test-reviewer", "not a fit")
        state = pipeline.read_state(); state["drafts"][ids[0]]["status"] = "approved"; pipeline.write_state(state)
        with self.assertRaises(pipeline.Refused):
            pipeline.step_send(self.rubric, only=ids[0])
        self.assertNotIn(ids[0], pipeline.step_send(self.rubric))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "outbox", ids[0] + ".txt")))

    def test_rejected_draft_is_never_sent_in_a_bulk_send(self):
        ids = self.drafted()
        pipeline.step_decide(ids[0], "rejected", "test-reviewer", "not a fit")
        self.assertNotIn(ids[0], pipeline.step_send(self.rubric))

    def test_a_decision_needs_a_named_person(self):
        i = self.drafted()[0]
        with self.assertRaises(pipeline.Refused):
            pipeline.step_decide(i, "approved", "   ")

    def test_a_decision_cannot_be_changed_afterwards(self):
        i = self.drafted()[0]
        pipeline.step_decide(i, "rejected", "test-reviewer")
        with self.assertRaises(pipeline.Refused):
            pipeline.step_decide(i, "approved", "test-reviewer")

    def test_send_limit_is_enforced(self):
        rubric = copy.deepcopy(self.rubric); rubric["limits"]["max_sends_per_run"] = 1
        ids = self.drafted()
        for i in ids[:3]: pipeline.step_decide(i, "approved", "test-reviewer")
        self.assertEqual(len(pipeline.step_send(rubric)), 1)

    def test_a_refused_send_is_written_to_the_log(self):
        i = self.drafted()[0]
        with self.assertRaises(pipeline.Refused): pipeline.step_send(self.rubric, only=i)
        self.assertIn("refused_send", read(pipeline.log_path()))


class AuditLogTests(Base):
    def make_log(self):
        ids = pipeline.step_draft(self.listings, self.profile, self.rubric)
        pipeline.step_decide(ids[0], "approved", "test-reviewer")
        pipeline.step_send(self.rubric)

    def test_untouched_log_verifies(self):
        self.make_log()
        ok, _ = pipeline.verify_log()
        self.assertTrue(ok)

    def test_an_edited_entry_is_detected(self):
        self.make_log()
        lines = read(pipeline.log_path()).splitlines()
        lines[1] = lines[1].replace('"drafted"', '"nothing_happened"')
        with open(pipeline.log_path(), "w") as f:
            f.write("\n".join(lines) + "\n")
        ok, msg = pipeline.verify_log()
        self.assertFalse(ok)
        self.assertIn("chain broken", msg)

    def test_a_deleted_entry_is_detected(self):
        self.make_log()
        lines = read(pipeline.log_path()).splitlines()
        del lines[1]
        with open(pipeline.log_path(), "w") as f:
            f.write("\n".join(lines) + "\n")
        self.assertFalse(pipeline.verify_log()[0])

    def test_truncating_the_end_of_the_log_is_detected(self):
        """Fault injection: cut the last three entries off. A chain alone cannot see this; the head file can."""
        self.make_log()
        lines = read(pipeline.log_path()).splitlines()
        with open(pipeline.log_path(), "w") as f:
            f.write("\n".join(lines[:-3]) + "\n")
        ok, msg = pipeline.verify_log()
        self.assertFalse(ok)
        self.assertIn("head file says", msg)

    def test_editing_the_last_entry_is_detected(self):
        self.make_log()
        lines = read(pipeline.log_path()).splitlines()
        lines[-1] = lines[-1].replace('"sent"', '"nothing"')
        with open(pipeline.log_path(), "w") as f:
            f.write("\n".join(lines) + "\n")
        ok, msg = pipeline.verify_log()
        self.assertFalse(ok)
        self.assertIn("head file", msg)

    def test_a_missing_head_file_is_not_reported_as_fine(self):
        self.make_log()
        os.remove(pipeline.head_path())
        self.assertFalse(pipeline.verify_log()[0])

    def test_garbage_in_the_log_is_reported_not_a_crash(self):
        self.make_log()
        lines = read(pipeline.log_path()).splitlines()
        lines[2] = "{not json"
        with open(pipeline.log_path(), "w") as f:
            f.write("\n".join(lines) + "\n")
        ok, msg = pipeline.verify_log()
        self.assertFalse(ok)
        self.assertIn("not valid", msg)

    def test_a_damaged_state_file_is_refused_not_a_crash(self):
        self.make_log()
        with open(pipeline.state_path(), "w") as f:
            f.write("{broken")
        with self.assertRaises(pipeline.Refused):
            pipeline.step_draft(self.listings, self.profile, self.rubric)

    def test_a_missing_log_is_not_reported_as_fine(self):
        ok, _ = pipeline.verify_log()
        self.assertFalse(ok)


class SafetyTests(Base):
    def test_reset_refuses_a_folder_that_holds_someone_elses_files(self):
        with open(os.path.join(self.tmp.name, "important.txt"), "w") as f:
            f.write("keep me")
        with self.assertRaises(pipeline.Refused):
            pipeline.clear_out()
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "important.txt")))

    def test_reset_removes_a_folder_that_holds_only_our_files_control(self):
        """The control for the test above: with only our own files, the same call deletes the folder."""
        pipeline.step_draft(self.listings, self.profile, self.rubric)
        pipeline.clear_out()
        self.assertFalse(os.path.exists(self.tmp.name))
        os.makedirs(self.tmp.name)


class WholeDemoTests(Base):
    def test_demo_runs_end_to_end_and_shows_the_refusal(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = pipeline.main(["demo"])
        text = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("REFUSED", text)
        self.assertIn("chain intact", text)
        self.assertTrue(os.listdir(os.path.join(self.tmp.name, "outbox")))

    def test_the_source_imports_nothing_that_could_reach_a_network(self):
        tree = ast.parse(read(os.path.join(ROOT, "pipeline.py")))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertEqual(names - {"argparse", "datetime", "hashlib", "json", "os", "shutil", "sys"}, set())

    def test_sample_data_holds_no_email_addresses(self):
        for f in ("data/sample_listings.json", "data/sample_profile.json", "rubric.json"):
            self.assertNotIn("@", read(os.path.join(ROOT, f)), f)


if __name__ == "__main__":
    unittest.main()
