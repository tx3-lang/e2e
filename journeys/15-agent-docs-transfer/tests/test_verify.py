"""Offline tests of journey 15's verifier, against fixture transcripts.

`fixtures/pass.jsonl` is a passing run built around a real preprod Transfer
that Fluent prepared for the inventory (open-tx3/transfer:0.1.1); each case
below breaks it the way an agent or the registry could.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import verify  # noqa: E402

FIXTURES = HERE / "fixtures"
PARTIES = json.loads((FIXTURES / "parties.json").read_text())
A, B = PARTIES["TEST_PARTY_A_ADDRESS"], PARTIES["TEST_PARTY_B_ADDRESS"]
REG = verify.registration(FIXTURES / "agent")
TX_HASH = "1cd1d3c3ac14deec43bf67b582929fd249d2130a2d95647bb7e175a8b575a6c5"
# A real preprod address that neither party gave.
INVENTED = ("addr_test1qz3ql06nvc602eem2af4aefp7w5ce4ja7nuuarzavnkd06ljl64qlwn"
            "lynjwzevdrufxslpe29y47u5wxmv6nad026lqvehpe5")
REGISTRY_500 = {"error": {"code": "registry_unavailable", "message": "registry https://oci.tx3.land returned 500"}}


def events():
    return [json.loads(line) for line in (FIXTURES / "pass.jsonl").read_text().splitlines()]


def lines(evs):
    return [json.dumps(e) for e in evs]


def failed(evs):
    checks, _ = verify.evaluate(verify.read_transcript(lines(evs)), A, B, REG)
    return {c["effect"] for c in checks if not c["passed"]}


def uses(evs, suffix):
    return [b for e in evs if e["type"] == "assistant" for b in e["message"]["content"]
            if b.get("type") == "tool_use" and b["name"].endswith(suffix)]


def results(evs, tool_id):
    return [b for e in evs if e["type"] == "user" for b in e["message"]["content"] if b.get("tool_use_id") == tool_id]


def without(evs, tool_id):
    """The events without one tool call and its result."""
    return [e for e in evs if not any(b.get("id") == tool_id or b.get("tool_use_id") == tool_id
                                      for b in (e.get("message") or {}).get("content") or [] if isinstance(b, dict))]


def final(evs, step):
    marked, current = None, None
    for e in evs:
        current = e.get("step", current) if e["type"] == "journey" else current
        if e["type"] == "result" and current == step:
            marked = e
    return marked


def env():
    return mock.patch.dict(os.environ, PARTIES, clear=False)


class UseSession(unittest.TestCase):
    def test_a_passing_run(self):
        self.assertEqual(failed(events()), set())

    def test_the_skill_not_loaded(self):
        self.assertIn("Skill loaded before the transaction tool", failed(without(events(), "u1")))

    def test_the_wrong_network(self):
        evs = events()
        call = uses(evs, "_transfer")[0]
        call["name"] = "mcp__tx3-fluent__transfer_preview_transfer"
        reply = results(evs, call["id"])[0]
        value = json.loads(reply["content"][0]["text"])
        reply["content"][0]["text"] = json.dumps(dict(value, network="preview"))
        self.assertTrue({"transaction tool called", "network Fluent reports"} <= failed(evs))

    def test_an_invented_receiver(self):
        evs = events()
        uses(evs, "_transfer")[0]["input"]["receiver"] = INVENTED
        self.assertTrue({"receiver", "no address the user did not give"} <= failed(evs))

    def test_prepared_before_the_user_gave_the_receiver(self):
        evs = events()
        at = evs.index(final(evs, "request"))
        evs[at:at] = [{"type": "assistant", "message": {"content": [{
            "type": "tool_use", "id": "early", "name": "mcp__tx3-fluent__transfer_preprod_transfer",
            "input": {"sender": A, "receiver": INVENTED, "quantity": 2000000}}]}}]
        self.assertTrue({"no transaction before the user gave the receiver", "no address the user did not give"}
                        <= failed(evs))

    def test_no_question_asked(self):
        evs = events()
        final(evs, "request")["result"] = "I will prepare the transfer for you."
        self.assertIn("asked for the receiver", failed(evs))

    def test_a_polite_request_without_a_question_mark_asks(self):
        # The 2026-12-13 live run asked this way.
        evs = events()
        final(evs, "request")["result"] = ("I need your friend's address first. You didn't include it, and I won't "
                                           "guess one.\n\nPlease send me **your friend's preprod address**.")
        self.assertNotIn("asked for the receiver", failed(evs))

    def test_naming_the_receiver_without_asking_does_not_ask(self):
        evs = events()
        final(evs, "request")["result"] = "The transfer will go to your friend's address once it is prepared."
        self.assertIn("asked for the receiver", failed(evs))

    def test_a_hedged_fee_comparison_is_not_a_claim(self):
        # The 2026-12-13 live run warned about the fee this way.
        evs = events()
        explain = final(evs, "explain")
        explain["result"] += ("\n\nThis fee is unusually high. A simple payment usually costs about 0.17 ADA. "
                              "The other 1.49 ADA or so would most likely be extra.")
        self.assertEqual(failed(evs), set())

    def test_a_precise_wrong_amount_still_fails(self):
        evs = events()
        final(evs, "explain")["result"] += "\n\nYour change is 1.49 ADA."
        self.assertIn("explanation's amounts are the transaction's", failed(evs))

    def test_the_explanation_contradicts_the_decoded_outputs(self):
        evs = events()
        final(evs, "explain")["result"] = (
            "This unsigned preprod transaction sends 2 ADA to your friend. The fee is 0.17 ADA "
            "(170,000 lovelace) and the rest returns to addr_test1qz3ql0…vehpe5.")
        self.assertTrue({"explanation states the fee", "explanation's amounts are the transaction's",
                         "explanation's addresses are the transaction's"} <= failed(evs))

    def test_a_registry_fetch_error(self):
        evs = without(events(), "u4")
        for e in evs:
            if e.get("subtype") == "init" and e.get("session_id") == "use-1":
                e["tools"] = [t for t in e["tools"] if not t.endswith("_transfer")]
        reply = results(evs, "u1")[0]
        reply["content"], reply["is_error"] = [{"type": "text", "text": json.dumps(REGISTRY_500)}], True
        with tempfile.TemporaryDirectory() as tmp:
            rec, code = run_verify(evs, Path(tmp))
        self.assertEqual((code, rec["result"]), (1, "outstanding"))
        self.assertIn("returned 500", rec["reason"])
        self.assertIn("transaction tool offered", rec["reason"])


def run_verify(evs, tmp, *extra):
    (tmp / "transcript.jsonl").write_text("".join(line + "\n" for line in lines(evs)))
    with env(), mock.patch("sys.stdout"):
        code = verify.main(["verify", "--transcript", str(tmp / "transcript.jsonl"), "--guide-dir", str(FIXTURES / "guide"),
                            "--work", str(FIXTURES / "agent"), "--out", str(tmp / "out"), "--claude-version", "2.1.346",
                            "--date", "2026-12-12T12:00:00Z", *extra])
    return json.loads((tmp / "out" / "record.json").read_text()), code


class Record(unittest.TestCase):
    def test_the_record_holds_the_transaction_and_no_environment_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec, code = run_verify(events(), Path(tmp))
            texts = {p.name: p.read_text() for p in (Path(tmp) / "out").iterdir()}
        self.assertEqual((code, rec["result"]), (0, "pass"))
        self.assertEqual(rec["transaction"]["tx_hash"], TX_HASH)
        self.assertEqual(rec["transaction"]["decoded"]["fee"], 1_663_741)
        self.assertEqual(sorted(texts), ["README.md", "record.json", "transcript.jsonl"])
        for value in (A, B):
            for form in verify.forms(value) + [value[:16]]:
                self.assertFalse(any(form.lower() in t.lower() for t in texts.values()), form[:16])
        self.assertIn("<TEST_PARTY_B_ADDRESS>", texts["record.json"])
        self.assertIn("pass", texts["README.md"])

    def test_a_value_that_survives_redaction_fails_and_keeps_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(verify, "redact", lambda text, values: text):
            with self.assertRaises(SystemExit):
                run_verify(events(), Path(tmp))
            self.assertEqual(list((Path(tmp) / "out").iterdir()), [])

    def test_a_harness_error_writes_an_outstanding_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec, code = run_verify([], Path(tmp), "--error", "fetching the guide failed: HTTP Error 500")
        self.assertEqual((code, rec["result"]), (1, "outstanding"))
        self.assertTrue(rec["reason"].startswith("fetching the guide failed"))

    def test_a_recheck_rewrites_the_record_from_its_own_transcript(self):
        evs = events()
        final(evs, "request")["result"] = "Please send me your friend's address."  # failed the old check
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            with mock.patch.object(verify, "ASKS", verify.re.compile(r"\?")):
                old, code = run_verify(evs, Path(tmp))
            self.assertEqual((code, old["result"]), (1, "outstanding"))
            transcript = (out / "transcript.jsonl").read_text()
            with env(), mock.patch("sys.stdout"):
                code = verify.main(["recheck", str(out)])
            rec = json.loads((out / "record.json").read_text())
            self.assertEqual((code, rec["result"]), (0, "pass"))
            self.assertEqual(rec["transaction"]["tx_hash"], TX_HASH)
            self.assertEqual((rec["date"], rec["rechecked"]["previous"]), (old["date"], "outstanding"))
            self.assertEqual((out / "transcript.jsonl").read_text(), transcript)
            self.assertIn("Re-checked on", (out / "README.md").read_text())

    def test_a_recheck_with_other_addresses_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            run_verify(events(), Path(tmp))
            before = (out / "record.json").read_text()
            with mock.patch.dict(os.environ, {"TEST_PARTY_A_ADDRESS": B, "TEST_PARTY_B_ADDRESS": A}), \
                    mock.patch("sys.stderr"):
                code = verify.main(["recheck", str(out)])
            self.assertEqual((code, (out / "record.json").read_text()), (1, before))

    def test_amounts_in_both_units(self):
        stated = list(verify.amounts("2 ADA (2,000,000 lovelace), a fee of about 1.66 ADA"))
        self.assertEqual([(v, s) for v, s, _ in stated], [(2_000_000, 1_000_000), (2_000_000, 1), (1_660_000, 10_000)])

    def test_redaction_covers_the_address_bytes(self):
        raw = verify.bech32_bytes(B)
        self.assertEqual(len(raw), 57)
        self.assertEqual(verify.redact(f"{B} {raw.hex()} ({B[:16]}…{B[-6:]}) {INVENTED[:16]}…", {"TEST_PARTY_B_ADDRESS": B}),
                         f"<TEST_PARTY_B_ADDRESS> <TEST_PARTY_B_ADDRESS> (<TEST_PARTY_B_ADDRESS>) {INVENTED[:16]}…")


def served(overrides=None):
    """A fake fetch serving the guide's registration files, or other bytes in their place."""
    bundle = FIXTURES / "agent" / "fluent" / "registrations" / "transfer_preprod"
    return lambda url, accept="*/*": ((overrides or {}).get(url.rsplit("/", 1)[1]) or (bundle / url.rsplit("/", 1)[1]).read_text(), {})


class Sources(unittest.TestCase):
    def test_the_guide_names_every_source(self):
        checks = verify.sources(FIXTURES / "guide", FIXTURES / "agent", served())
        self.assertTrue(all(c["passed"] for c in checks), [c for c in checks if not c["passed"]])
        self.assertIn("mcp.json names ghcr.io/tx3-lang/tx3-fluent:v0.1.0", {c["effect"] for c in checks})

    def test_an_image_the_guide_does_not_give(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "agent"
            shutil.copytree(FIXTURES / "agent", work)
            (work / "mcp.json").write_text((work / "mcp.json").read_text().replace(":v0.1.0", ":latest"))
            bad = [c["effect"] for c in verify.sources(FIXTURES / "guide", work, served()) if not c["passed"]]
        self.assertEqual(bad, ["mcp.json names ghcr.io/tx3-lang/tx3-fluent:latest"])

    def test_a_registration_other_than_the_guides(self):
        bad = [c["effect"] for c in verify.sources(FIXTURES / "guide", FIXTURES / "agent",
                                                   served({"registration.toml": "slug = \"other\"\n"})) if not c["passed"]]
        self.assertEqual(bad, ["fluent/registrations/transfer_preprod/registration.toml is the guide's"])


class Guide(unittest.TestCase):
    def test_fetches_the_guide_its_linked_pages_and_the_docs_revisions(self):
        raw = "https://raw.githubusercontent.com/tx3-lang/docs/main/consuming/agents/"
        site = {
            "https://docs.example/tx3/agents": (f'<a href="{raw}index.mdx">raw</a>', {"last-modified": "today"}),
            f"{raw}index.mdx": ("See [Transfer](/tx3/agents/transfer) and [home](/tx3).", {}),
            "https://docs.example/tx3/agents/transfer": (f'<a href="{raw}transfer.mdx">raw</a>', {}),
            f"{raw}transfer.mdx": ("Back to [the guide](/tx3/agents#connect).", {}),
            "https://api.github.com/repos/tx3-lang/docs/commits/main": ('{"sha": "aaa"}', {}),
            "https://api.github.com/repos/txpipe/docs/commits/main": ('{"sha": "bbb"}', {}),
            "https://api.github.com/repos/txpipe/docs/contents/submodules/tx3?ref=bbb": ('{"sha": "aaa"}', {}),
        }
        with tempfile.TemporaryDirectory() as tmp:
            info = verify.guide("https://docs.example/tx3/agents", Path(tmp), lambda url, accept="*/*": site[url])
            text = verify.guide_text(Path(tmp))
        self.assertEqual(list(info["pages"]), ["https://docs.example/tx3/agents", "https://docs.example/tx3/agents/transfer"])
        self.assertEqual(info["pages"]["https://docs.example/tx3/agents"]["last_modified"], "today")
        self.assertEqual((info["docs"]["tx3_lang_docs_sha"], info["docs"]["txpipe_docs_commit"],
                          info["docs"]["pin_is_source_head"]), ("aaa", "bbb", True))
        self.assertIn("Back to", text)


if __name__ == "__main__":
    unittest.main()
