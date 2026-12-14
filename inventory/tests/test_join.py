"""The inventory join: when a row is complete, and why it is not."""

import copy
import unittest

from support import CONFIG, BASELINE, complete_records, identity, proto, readme_for, row, spec

import inventory


def fluent_row(**changes) -> dict:
    """A tools-and-Skills row (`fluent_tools.build_row`) for the fixture release."""
    ident = identity()
    out = {"id": "swap", "coordinate": "example/swap", "version": ident["version"],
           "manifest_digest": ident["manifest_digest"], "tii_digest": ident["tii_digest"],
           "network": ident["network"], "operation": ident["operation"], "status": "complete", "missing": [],
           "tool": "swap_preprod_place_order", "skill_digest": "sha256:" + "4" * 64,
           "journey": {"file": "evidence/swap/x-tools.json", "date": "2026-12-14T09:57:19Z",
                       "run_url": "https://example.test/actions/runs/1"}}
    out.update(changes)
    return out


def replace(records, kind, **changes):
    out = copy.deepcopy(records)
    for rec in out:
        if rec["kind"] == kind:
            rec.update(changes)
    return out


class Complete(unittest.TestCase):
    def test_every_item_for_one_release(self):
        r = row(complete_records(identity()))
        self.assertEqual((r["status"], r["missing"]), ("complete", []))
        self.assertEqual(set(r["evidence"]), set(inventory.BUNDLE))
        self.assertEqual((r["test_date"], r["within_period"]), ("2026-11-20T12:00:00Z", True))

    def test_retried_identical_release_still_complete(self):
        records = complete_records(identity())
        self.assertEqual(row(records + [copy.deepcopy(records[0])])["status"], "complete")

    def test_complete_while_sign_off_is_still_requested(self):
        records = replace(complete_records(identity()), "release", sign_off={"status": "requested", "date": "2026-11-21"})
        r = row(records)
        self.assertEqual((r["status"], r["missing"], r["sign_off"]), ("complete", [], "requested"))
        cfg = dict(CONFIG, title="T", summary="S")
        baseline = dict(BASELINE, summary="B", registry_page="https://tx3.land/protocol/")
        text = inventory.render_markdown(cfg, baseline, [r])
        self.assertIn("| sign-off | requested (2026-11-21; receipt kept internally) |", text)
        self.assertIn("New protocols complete: 1 of 1", text)

    def test_complete_without_any_sign_off(self):
        records = replace(complete_records(identity()), "release", sign_off=None)
        r = row(records)
        self.assertEqual((r["status"], r["sign_off"]), ("complete", None))
        cfg = dict(CONFIG, title="T", summary="S")
        baseline = dict(BASELINE, summary="B", registry_page="https://tx3.land/protocol/")
        text = inventory.render_markdown(cfg, baseline, [r])
        self.assertIn("| sign-off | absent (receipt kept internally) |", text)

    def test_undated_sign_off_renders_without_a_date(self):
        records = replace(complete_records(identity()), "release", sign_off={"status": "recorded"})
        r = row(records)
        cfg = dict(CONFIG, title="T", summary="S")
        baseline = dict(BASELINE, summary="B", registry_page="https://tx3.land/protocol/")
        text = inventory.render_markdown(cfg, baseline, [r])
        self.assertIn("| sign-off | recorded (receipt kept internally) |", text)

    def test_readme_without_the_bundle_links_is_a_note_not_a_gap(self):
        """The release README need not link docs, example, tools or Skill: the row links them."""
        s = spec(identity())
        readme = readme_for(s)
        for key in ("docs_url", "example_url", "tools_url", "skill_url"):
            readme = readme.replace(s["links"][key], "")
        rec = inventory.registry_record(s, readme, "2026-11-20T13:00:00Z", get=lambda url: {"status": 200, "ok": True})
        self.assertEqual(rec["result"], "outstanding")
        records = [rec if r["kind"] == "registry" else r for r in complete_records(identity())]
        r = row(records)
        self.assertEqual((r["status"], r["missing"]), ("complete", []))
        self.assertEqual(r["notes"], ["registry: the release README does not yet carry the docs link, example link, "
                                      "tools link, skill link; the docs and tools evidence below gives them"])
        cfg = dict(CONFIG, title="T", summary="S")
        baseline = dict(BASELINE, summary="B", registry_page="https://tx3.land/protocol/")
        text = inventory.render_markdown(cfg, baseline, [r])
        self.assertIn("Notes (not outstanding):", text)
        self.assertIn("New protocols complete: 1 of 1", text)

    def test_dead_docs_link_in_the_registry_check_is_left_to_the_docs_item(self):
        s = spec(identity())
        dead = s["links"]["docs_url"]
        rec = inventory.registry_record(
            s, readme_for(s), "2026-11-20T13:00:00Z",
            get=lambda url: {"status": 404, "ok": False} if url == dead else {"status": 200, "ok": True},
        )
        records = [rec if r["kind"] == "registry" else r for r in complete_records(identity())]
        self.assertEqual(row(records)["missing"], [])

    def test_tools_from_the_tools_and_skills_row_of_the_same_release(self):
        records = [r for r in complete_records(identity()) if r["kind"] != "tools"]
        r = row(records, fluent=fluent_row())
        self.assertEqual((r["status"], r["missing"]), ("complete", []))
        self.assertEqual(r["evidence"]["tools"], {"file": "tools-and-skills/README.md#swap", "date": "2026-12-14T09:57:19Z"})
        self.assertEqual((r["test_date"], r["within_period"]), ("2026-11-20T12:00:00Z", True))

    def test_a_tools_record_of_its_own_wins_over_the_tools_and_skills_row(self):
        fluent = dict(fluent_row(), status="outstanding", missing=["x"])
        r = row(complete_records(identity()), fluent=fluent)
        self.assertEqual((r["status"], r["evidence"]["tools"]["file"][-10:]), ("complete", "tools.json"))

    def test_test_date_outside_the_period_is_flagged_not_hidden(self):
        r = row(complete_records(identity(), day="2026-12-02"))
        self.assertEqual((r["status"], r["within_period"]), ("complete", False))


class Outstanding(unittest.TestCase):
    def test_nothing_recorded_names_every_item(self):
        r = row([])
        self.assertEqual(r["status"], "outstanding")
        self.assertEqual([m.split(":")[0] for m in r["missing"]], ["release", "reconciliation", *inventory.BUNDLE])

    def test_stale_bundle_version(self):
        records = complete_records(identity())
        newer = copy.deepcopy(records[0])
        newer.update(identity=identity(version="0.2.0"), date="2026-11-21T09:00:00Z")
        r = row(records + [newer])
        self.assertEqual(r["identity"]["version"], "0.2.0")
        self.assertIn(
            "resolution: latest evidence is for another release (version 0.1.0); rerun it for 0.2.0", r["missing"]
        )
        self.assertEqual(len([m for m in r["missing"] if "another release" in m]), len(inventory.BUNDLE))

    def test_wrong_network_resolve(self):
        records = replace(complete_records(identity()), "resolution", identity=identity(network="mainnet"))
        self.assertEqual(
            row(records)["missing"],
            ["resolution: latest evidence is for another release (network mainnet); rerun it for 0.1.0"],
        )

    def test_release_on_another_network_than_selected(self):
        r = row(complete_records(identity(network="mainnet")))
        self.assertIn("release: network mainnet differs from the selected preprod", r["missing"])

    def test_missing_language_record(self):
        records = complete_records(identity())
        clients = next(rec for rec in records if rec["kind"] == "clients")
        clients["languages"] = [x for x in clients["languages"] if x["language"] != "swift"]
        r = row(records)
        self.assertEqual(r["missing"], ["clients: swift record missing"])
        self.assertEqual(len(clients["languages"]), len(CONFIG["clients"]) - 1)

    def test_language_without_its_run(self):
        records = complete_records(identity())
        next(rec for rec in records if rec["kind"] == "clients")["languages"][0].update(run_url="", result="fail")
        first = next(iter(CONFIG["clients"]))
        self.assertEqual(row(records)["missing"], [f"clients: {first} missing run_url", f"clients: {first} result fail"])

    def test_dead_registry_link(self):
        s = spec(identity())
        dead = s["links"]["source_url"]
        rec = inventory.registry_record(
            s, readme_for(s), "2026-11-20T13:00:00Z",
            get=lambda url: {"status": 404, "ok": False} if url == dead else {"status": 200, "ok": True},
        )
        records = [rec if r["kind"] == "registry" else r for r in complete_records(identity())]
        self.assertEqual(row(records)["missing"], [f"registry: dead link {dead} (404)"])

    def test_readme_without_a_package_reference(self):
        s = spec(identity())
        language, marker = next(iter(s["packages"].items()))
        rec = inventory.registry_record(s, readme_for(s).replace(marker, ""), "2026-11-20T13:00:00Z",
                                        get=lambda url: {"status": 200, "ok": True})
        records = [rec if r["kind"] == "registry" else r for r in complete_records(identity())]
        self.assertEqual(row(records)["missing"], [f"registry: README lacks {language} package reference"])

    def test_failed_docs_readback_keeps_its_diagnosis(self):
        p = proto(docs={"docs_url": "https://example.test/swap/docs", "example_url": "https://example.test/swap/docs"})
        rec = inventory.docs_record(p, "2026-12-14T11:00:00Z", get=lambda url: {"status": 404, "ok": False})
        self.assertEqual((rec["result"], [l["url"] for l in rec["links"]]),
                         ("outstanding", ["https://example.test/swap/docs"]))
        records = [dict(rec, identity=identity()) if r["kind"] == "docs" else r for r in complete_records(identity())]
        self.assertEqual(row(records)["missing"], ["docs: dead link https://example.test/swap/docs (404)"])

    def test_docs_without_a_readback_do_not_count(self):
        records = complete_records(identity())
        next(r for r in records if r["kind"] == "docs").pop("links")
        self.assertEqual(row(records)["missing"], ["docs: docs_url not read back", "docs: example_url not read back"])

    def test_tools_row_outstanding_names_its_reasons(self):
        records = [r for r in complete_records(identity()) if r["kind"] != "tools"]
        fluent = dict(fluent_row(), status="outstanding", missing=["operation prepared (expected x, got y)"])
        self.assertEqual(row(records, fluent=fluent)["missing"],
                         ["tools: tools-and-Skills row outstanding: operation prepared (expected x, got y)"])

    def test_tools_row_for_another_release_does_not_count(self):
        records = [r for r in complete_records(identity()) if r["kind"] != "tools"]
        fluent = fluent_row(version="0.0.9", tii_digest="sha256:" + "7" * 64)
        self.assertEqual(row(records, fluent=fluent)["missing"],
                         ["tools: the tools-and-Skills row is for another release "
                          f"(version 0.0.9, tii_digest sha256:{'7' * 64})"])

    def test_no_tools_row_and_no_tools_record(self):
        records = [r for r in complete_records(identity()) if r["kind"] != "tools"]
        self.assertEqual(row(records)["missing"], ["tools: no evidence for 0.1.0 yet"])

    def test_duplicate_versions_with_different_digests(self):
        records = complete_records(identity())
        clash = copy.deepcopy(records[0])
        clash["identity"]["manifest_digest"] = "sha256:" + "9" * 64
        r = row(records + [clash])
        self.assertIn(
            "release: version 0.1.0 recorded with conflicting identities; a published version is never replaced",
            r["missing"],
        )

    def test_a_release_filling_an_empty_field_is_a_correction_not_a_conflict(self):
        records = complete_records(identity())
        first = copy.deepcopy(records[0])
        first.update(date="2026-11-20T08:00:00Z")
        first["identity"]["git_sha"] = None
        self.assertIn("release: git_sha missing", row([first])["missing"])
        r = row([first] + records)
        self.assertEqual((r["status"], r["missing"]), ("complete", []))
        self.assertEqual([h["reason"] for h in r["history"] if h["kind"] == "release"], [None, None])

    def test_a_corrected_release_keeps_the_evidence_recorded_before_it(self):
        records = complete_records(dict(identity(), git_sha=None))
        self.assertEqual(row(records)["missing"], ["release: git_sha missing"])
        corrected = dict(copy.deepcopy(records[0]), date="2026-11-21T09:00:00Z", identity=identity())
        r = row(records + [corrected])
        self.assertEqual((r["identity"], r["status"], r["missing"]), (identity(), "complete", []))
        self.assertEqual(set(r["evidence"]), set(inventory.BUNDLE))
        self.assertEqual(r["release"]["date"], records[0]["date"], "a correction keeps the first release date")
        self.assertEqual(r["release"]["source_tag"], corrected["source_tag"])

    def test_a_conflicting_correction_does_not_carry_the_evidence(self):
        records = complete_records(dict(identity(), git_sha=None))
        clash = dict(copy.deepcopy(records[0]), date="2026-11-21T09:00:00Z",
                     identity=dict(identity(), manifest_digest="sha256:" + "9" * 64))
        r = row(records + [clash])
        self.assertIn("release: version 0.1.0 recorded with conflicting identities; a published version is never replaced",
                      r["missing"])
        self.assertIn(f"resolution: latest evidence is for another release (manifest_digest sha256:{'1' * 64}); "
                      "rerun it for 0.1.0", r["missing"])
        self.assertEqual(r["evidence"], {})

    def test_another_release_names_the_field_its_evidence_left_unstated(self):
        records = complete_records(identity())
        next(rec for rec in records if rec["kind"] == "docs")["identity"] = dict(identity(), git_sha=None)
        self.assertEqual(row(records)["missing"],
                         ["docs: latest evidence is for another release (git_sha unstated); rerun it for 0.1.0"])

    def test_an_old_version_conflict_does_not_block_the_current_release(self):
        records = complete_records(identity())
        old = copy.deepcopy(records[0])
        old.update(identity=identity(version="0.0.9"), date="2026-11-01T09:00:00Z")
        clash = copy.deepcopy(old)
        clash["identity"]["manifest_digest"] = "sha256:" + "9" * 64
        r = row(records + [old, clash])
        self.assertEqual((r["status"], r["missing"]), ("complete", []))
        self.assertEqual([h["reason"] for h in r["history"] if h["version"] == "0.0.9"],
                         ["version 0.0.9 recorded with conflicting identities"] * 2)

    def test_a_release_without_a_version_cannot_break_the_join(self):
        records = complete_records(identity())
        unversioned = copy.deepcopy(records[0])
        unversioned["identity"]["version"] = None
        r = row(records + [unversioned])
        self.assertEqual((r["identity"]["version"], r["status"]), ("0.1.0", "complete"))

    def test_language_row_for_another_release(self):
        records = complete_records(identity())
        next(rec for rec in records if rec["kind"] == "clients")["languages"][0]["version"] = "0.0.9"
        first = next(iter(CONFIG["clients"]))
        self.assertEqual(row(records)["missing"], [f"clients: {first} row is for another release (version 0.0.9)"])

    def test_release_without_a_digest(self):
        records = replace(complete_records(identity()), "release", identity=dict(identity(), tii_digest=None))
        self.assertIn("release: tii_digest missing", row(records)["missing"])

    def test_failed_resolution_keeps_its_diagnosis(self):
        records = replace(complete_records(identity()), "resolution", result="outstanding",
                          reason="endpoint error -32002: Input not resolved")
        self.assertIn("resolution: endpoint error -32002: Input not resolved", row(records)["missing"])

    def test_tool_for_another_operation(self):
        records = replace(complete_records(identity()), "tools", tool_operation="cancel_order")
        self.assertEqual(row(records)["missing"], ["tools: tool operation cancel_order differs from place_order"])

    def test_identity_already_counted_or_not_new(self):
        r = row(complete_records(identity("open-tx3/transfer")), coordinate="open-tx3/transfer")
        self.assertIn("reconciliation: open-tx3/transfer is already counted in Milestone 1.1", r["missing"])
        records = replace(complete_records(identity()), "reconciliation", result="duplicate", reason="same as x/y")
        self.assertEqual(row(records)["missing"], ["reconciliation: duplicate: same as x/y"])


class Rendering(unittest.TestCase):
    def test_incomplete_team_cannot_hide_a_complete_one(self):
        done = row(complete_records(identity()))
        waiting = inventory.build_row(CONFIG, BASELINE, proto("example/lending"), [])
        cfg = dict(CONFIG, title="T", summary="S")
        baseline = dict(BASELINE, summary="B", registry_page="https://tx3.land/protocol/")
        for rows in ([done, waiting], [waiting, done]):
            text = inventory.render_markdown(cfg, baseline, rows)
            self.assertIn("New protocols complete: 1 of 2 (example/swap).", text)
            self.assertIn("| [example/swap](#swap) | Example team | `place_order` | preprod | `example/swap:0.1.0` | complete |", text)
            self.assertIn("outstanding (7)", text)


if __name__ == "__main__":
    unittest.main()
