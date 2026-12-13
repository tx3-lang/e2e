"""Journey 14 and the tools-and-Skills inventory, offline: a recorded MCP transcript of the
iteration-2 Fluent serving the hosted transfer registration, mutated case by case."""

import contextlib
import copy
import io
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

from support import FIXTURES

import fluent_tools
import inventory

REPO = Path(fluent_tools.__file__).resolve().parents[2]
RECORDED = FIXTURES / "fluent"
TRANSCRIPT = json.loads((RECORDED / "transfer-preprod-transcript.json").read_text())
SKILL_TEXT = (RECORDED / "transfer-skill-layer.md").read_text()
MANIFEST = (RECORDED / "transfer-manifest.json").read_bytes()
MANIFEST_DIGEST = "sha256:8d0f5230c24c8d2c88b7dc7d37ccd643dc60e6c589d7a2d495ed84b3b04cf46a"
SKILL_DIGEST = "sha256:e78bc29f21a67dac8bdcc251213b8f6972a358cc7b5389ae9e7b760817963a46"
TII_DIGEST = "sha256:fc399e6e1f42a0f742c690be9adeaf942f5ad954636775f131ee3ff6bdeef793"
RUN_URL = "https://github.com/tx3-lang/e2e/actions/runs/1"
DATE = "2026-12-10T23:22:53Z"
REGISTRATION = f"""# open-tx3/transfer 0.1.1
slug = "transfer"

[protocol]
scope = "open-tx3"
name = "transfer"
version = "{{version}}"
source = "registry"

[protocol.registry]
url = "{{url}}"
ref = "open-tx3/transfer:{{version}}"
manifest_digest = "{MANIFEST_DIGEST}"

[artifact]
tii_digest = "{TII_DIGEST}"
"""
# Hypothetical: the iteration-2 Fluent never names an amount or a remedy (OPAQUE is its fixed reply),
# so this stands for the answer an upstream fix would give, to exercise the passing grade.
ACTIONABLE = {"code": "insufficient_funds",
              "message": "insufficient funds: the sender holds 0 lovelace and needs 2,170,000 lovelace; "
                         "fund the address, or lower the amount",
              "details": {"input": "source"}}
OPAQUE = {"code": "insufficient_funds", "message": "insufficient funds to build the transaction",
          "details": {"input": "source"}}


def error_reply(error):
    return {"jsonrpc": "2.0", "id": 5, "result": {
        "isError": True, "content": [{"type": "text", "text": json.dumps({"error": error})}]}}


def transcript(diagnostic=ACTIONABLE):
    """The recorded conversation, its insufficient-funds answer replaced by `diagnostic`."""
    t = copy.deepcopy(TRANSCRIPT)
    t[-1]["response"] = error_reply(diagnostic)
    return t


def step(t, name):
    return next(e for e in t if e["step"] == name)


def _put(data, parts, value):
    """`data` with `value` placed at the dotted `parts`, in the shape `inventory.at_path` reads."""
    if not parts:
        return value
    head, rest = parts[0], parts[1:]
    if head.isdigit():
        data = data if isinstance(data, list) else []
        data += [None] * (int(head) + 1 - len(data))
        data[int(head)] = _put(data[int(head)], rest, value)
    else:
        data = data if isinstance(data, dict) else {}
        data[head] = _put(data.get(head), rest, value)
    return data


VALUE_KEYS = {"lovelace", "lovelace_parts", "assets", "assets_include", "datum"}


def satisfying(expect):
    """A decoded-transaction summary that has exactly the effects `expect` states."""
    outputs = []
    for want in expect.get("outputs", []):
        datum = None
        for d in want.get("datum", []):
            datum = _put(datum, d["path"].split("."), d["equals"])
        lovelace = want.get("lovelace", sum((want.get("lovelace_parts") or {}).values()))
        assets = dict(want.get("assets", {}), **want.get("assets_include", {}))
        outputs.append({"address": want["address"], "lovelace": lovelace, "assets": assets, "datum": datum})
    return {"outputs": outputs, "inputs": [i["ref"] for i in expect.get("spends", [])],
            "reference_inputs": [i["ref"] for i in expect.get("references", [])],
            "required_signers": [i["key_hash"] for i in expect.get("signers", [])],
            "mint": {m["unit"]: m["amount"] for m in expect.get("mint", [])}}


def write_registrations(folder: Path, url="https://oci.tx3.land", version="0.1.1"):
    (folder / "transfer").mkdir(parents=True)
    (folder / "transfer" / "registration.toml").write_text(REGISTRATION.format(url=url, version=version))
    return folder


class Inventory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = self.dir / "tools-and-skills"
        self.root.mkdir()
        shutil.copy(fluent_tools.DEFAULT_ROOT / "protocols.json", self.root)
        regs = write_registrations(self.dir / "registrations")
        fluent = {"image": "ghcr.io/tx3-lang/tx3-fluent:sha-1ba8047", "ref": "1" * 40, "commit": "1" * 40,
                  "image_digest": "ghcr.io/tx3-lang/tx3-fluent@sha256:" + "3" * 64, "run_url": RUN_URL}
        self.spec = fluent_tools.build_spec(self.root, "transfer", regs, fluent)
        self.regs = regs

    def tearDown(self):
        self.tmp.cleanup()

    def evaluate(self, t=None, skill=(SKILL_DIGEST, SKILL_TEXT), spec=None):
        return fluent_tools.evaluate(spec or self.spec, t if t is not None else transcript(), skill, DATE)

    def row(self, pid="transfer"):
        fluent_tools.render(self.root)
        return inventory.load(self.root / "rows" / f"{pid}.json")

    def store(self, rec, pid="transfer"):
        return inventory.add_record(self.root, pid, rec)

    def failed(self, rec):
        return [c["effect"] for c in rec["checks"] if not c["passed"]]

    def test_spec_selects_the_reviewed_registration(self):
        self.assertNotIn("missing", self.spec)
        self.assertEqual(self.spec["tool"], "transfer_preprod_transfer")
        self.assertEqual(self.spec["identity"]["manifest_digest"], MANIFEST_DIGEST)
        self.assertIn('registration = "transfer"\nprofile = "preprod"',
                      fluent_tools.fluent_config(self.spec, "/data"))

    def test_complete_row(self):
        rec, tx = self.evaluate()
        self.assertEqual((rec["result"], self.failed(rec)), ("pass", []))
        self.assertEqual(inventory.decode_tx(tx)["tx_hash"], rec["tx_hash"])
        self.assertTrue(rec["diagnostic"]["actionable"])
        self.store(rec)
        row = self.row()
        self.assertEqual((row["status"], row["missing"]), ("complete", []))
        self.assertEqual((row["manifest_digest"], row["tii_digest"], row["skill_digest"]),
                         (MANIFEST_DIGEST, TII_DIGEST, SKILL_DIGEST))
        self.assertEqual(row["registration_url"],
                         f"https://github.com/tx3-lang/tx3-fluent/tree/{'1' * 40}/deploy/hosted/registrations/transfer")
        self.assertEqual(row["journey"]["run_url"], RUN_URL)
        self.assertEqual(fluent_tools.render(self.root, check=True), 0)

    def test_a_record_without_a_run_url_is_not_complete(self):
        self.spec["fluent"]["run_url"] = None
        self.store(self.evaluate()[0])
        self.assertIn("run URL missing: the record is not from a dispatched run", self.row()["missing"])

    def test_wrong_network(self):
        t = transcript()
        result = step(t, "operation")["response"]["result"]
        result["structuredContent"]["network"] = "mainnet"
        rec, _ = self.evaluate(t)
        self.assertEqual(self.failed(rec), ["network Fluent resolved on"])
        self.spec["identity"]["network"] = self.spec["expect"]["network"] = "mainnet"
        rec, _ = self.evaluate(transcript())
        self.assertIn("network", self.failed(rec))

    def test_wrong_amount_or_recipient(self):
        self.spec["expect"]["outputs"][0]["lovelace"] = 3_000_000
        self.assertEqual(self.failed(self.evaluate()[0]), ["payment to the receiver: lovelace"])
        self.spec["expect"]["outputs"][0]["address"] = self.spec["diagnostic"]["address"]
        self.assertEqual(self.failed(self.evaluate()[0]), ["payment to the receiver"])

    def test_skill_digest_mismatch(self):
        rec, _ = self.evaluate(skill=(SKILL_DIGEST, SKILL_TEXT.replace("Transfer", "Tranfser", 1)))
        self.assertEqual(self.failed(rec), ["skill is the artifact's skill layer"])
        self.store(rec)
        self.assertEqual(self.row()["status"], "outstanding")
        blobs = {"manifests": MANIFEST, "blobs": SKILL_TEXT.encode() + b"\n"}
        with self.assertRaisesRegex(ValueError, "a skill other than"):
            fluent_tools.skill_layer(self.spec, lambda url, *_: blobs[url.split("/")[-2]])

    def test_the_served_skill_is_the_layer(self):
        self.assertEqual(fluent_tools.skill_layer(self.spec, lambda url, *_: MANIFEST if "/manifests/" in url
                                                  else SKILL_TEXT.encode()), (SKILL_DIGEST, SKILL_TEXT))

    def test_missing_tool(self):
        t = transcript()
        listed = step(t, "tools")["response"]["result"]["tools"]
        listed[:] = [tool for tool in listed if tool["name"] != "transfer_preprod_transfer"]
        step(t, "operation")["response"] = {"jsonrpc": "2.0", "id": 4,
                                            "error": {"code": -32602, "message": "tool not found"}}
        rec, tx = self.evaluate(t)
        self.assertEqual(self.failed(rec), ["tool listed", "operation prepared"])
        self.assertIsNone(tx)
        self.assertIn("JSON-RPC error -32602: tool not found", rec["reason"])

    def test_stale_version(self):
        stale = write_registrations(self.dir / "stale", version="0.1.0")
        spec = fluent_tools.build_spec(self.root, "transfer", stale, self.spec["fluent"])
        self.assertEqual(spec["missing"], f"stale version: the registration at {'1' * 40} pins 0.1.0, "
                                          "the inventory names 0.1.1")
        rec, _ = self.evaluate()
        rec["identity"] = dict(rec["identity"], version="0.1.0")
        self.store(rec)
        self.assertEqual(self.row()["missing"], ["stale version: the latest journey ran 0.1.0; rerun it for 0.1.1"])

    def test_a_record_for_another_operation_network_or_tool_is_not_complete(self):
        cfg = inventory.load(self.root / "protocols.json")
        proto = next(p for p in cfg["protocols"] if p["id"] == "transfer")
        rec, _ = self.evaluate()
        rec["_file"] = "evidence/transfer/x.json"
        self.assertEqual(fluent_tools.build_row(cfg, proto, [rec])["status"], "complete")
        cases = {
            "coordinate": ({"identity": dict(rec["identity"], scope="someone", name="else")},
                           "other package: the latest journey ran someone/else; the inventory names open-tx3/transfer"),
            "operation": ({"identity": dict(rec["identity"], operation="create_cdp")},
                          "other operation: the latest journey ran create_cdp; the inventory names transfer"),
            "network": ({"identity": dict(rec["identity"], network="mainnet")},
                        "other network: the latest journey ran mainnet; the inventory names preprod"),
            "tool": ({"tool_name": "transfer_mainnet_create_cdp"},
                     "other tool: the latest journey called transfer_mainnet_create_cdp, not transfer_preprod_transfer"),
        }
        for name, (change, gap) in cases.items():
            with self.subTest(name):
                row = fluent_tools.build_row(cfg, proto, [dict(rec, **change)])
                self.assertEqual((row["status"], row["missing"]), ("outstanding", [gap]))
        renamed = dict(proto, coordinate="open-tx3/transfer-v2")
        self.assertEqual(fluent_tools.build_row(cfg, renamed, [rec])["missing"],
                         ["other package: the latest journey ran open-tx3/transfer; "
                          "the inventory names open-tx3/transfer-v2"])
        tool_less = dict(rec, tool_name=None)
        self.assertIn("other tool: the latest journey called None, not transfer_preprod_transfer",
                      fluent_tools.build_row(cfg, proto, [tool_less])["missing"])

    def test_every_example_loads_and_states_checkable_effects(self):
        empty = {"outputs": [], "inputs": [], "reference_inputs": [], "required_signers": [], "mint": {}}
        cfg = inventory.load(fluent_tools.DEFAULT_ROOT / "protocols.json")
        for proto in (p for p in cfg["protocols"] if not p.get("outstanding")):
            with self.subTest(proto["id"]):
                example = fluent_tools.INVENTORY / "expect" / proto["id"] / proto["version"]
                self.assertIsInstance(inventory.load(example / "inputs.json"), dict)
                expect = inventory.load(example / "expect.json")
                self.assertEqual(expect["network"], proto["network"])
                for want in expect.get("outputs", []):  # an address alone says nothing about what it receives
                    self.assertTrue(VALUE_KEYS & want.keys(), want["effect"])
                stated = [c for c in inventory.compare(satisfying(expect), expect) if c["effect"] != "network"]
                self.assertTrue(stated)
                self.assertEqual([c for c in stated if not c["passed"]], [])
                missed = [c for c in inventory.compare(empty, expect)[1:] if c["effect"] != "outputs: only stated"]
                self.assertEqual([c for c in missed if c["passed"]], [])
        examples = sorted(fluent_tools.INVENTORY.glob("expect/*/*/*.json"))
        self.assertEqual({p.name for p in examples}, {"inputs.json", "expect.json"})
        for path in examples:
            with self.subTest(str(path.relative_to(fluent_tools.INVENTORY))):
                inventory.load(path)

    def test_an_example_fails_a_transaction_that_skips_a_checked_effect(self):
        def failures(proto, effect, **change):
            expect = inventory.load(fluent_tools.INVENTORY / "expect" / proto / "0.1.1" / "expect.json")
            summary = satisfying(expect)
            out = next(o for o, w in zip(summary["outputs"], expect["outputs"]) if w["effect"] == effect)
            out.update(change)
            return [c["effect"] for c in inventory.compare(summary, expect) if not c["passed"]]

        no_fee = "asteria updated: lovelace"
        self.assertEqual(failures("asteria", "asteria updated", lovelace=25_966_797), [no_fee])
        same_counter = {"constructor": 0, "fields": [{"int": 66}, {"bytes": "00" * 28}]}
        self.assertEqual(failures("asteria", "asteria updated", datum=same_counter),
                         ["asteria updated: ship counter increased", "asteria updated: shipyard policy kept"])
        before = {"list": [{"list": [{"int": 0}] * 5}, {"int": 610400975}]}
        self.assertEqual(failures("liqwid-v2", "action successor", datum=before),
                         ["action successor: batch supplied lovelace", "action successor: batch qADA minted"])
        expect = inventory.load(fluent_tools.INVENTORY / "expect" / "asteria" / "0.1.1" / "expect.json")
        summary = dict(satisfying(expect), inputs=[])
        self.assertEqual([c["effect"] for c in inventory.compare(summary, expect) if not c["passed"]],
                         ["asteria input"])
        expect = inventory.load(fluent_tools.INVENTORY / "expect" / "liqwid-v2" / "0.1.1" / "expect.json")
        stranger = ("addr_test1qr0ptck76cpvpve5af8rhmsz3amek36pszjtpyyteh5akhkejl3lnzgadpq8arwkxmeg4wkncfpv09"
                    "uhs8lqc8ugjl3qcqsqkf")
        summary = satisfying(expect)
        summary["outputs"].append({"address": stranger, "lovelace": 50_000_000, "assets": {}, "datum": None})
        self.assertEqual([(c["effect"], c["actual"]) for c in inventory.compare(summary, expect) if not c["passed"]],
                         [("outputs: only stated", [stranger])])

    def test_an_unreadable_example_still_writes_an_outstanding_record(self):
        out = self.dir / "evidence"
        data = self.dir / "data"
        data.mkdir()
        broken = self.dir / "inventory"
        shutil.copytree(fluent_tools.INVENTORY / "tools-and-skills", broken / "tools-and-skills",
                        ignore=shutil.ignore_patterns("evidence", "rows"))
        example = broken / "expect" / "transfer" / "0.1.1"
        example.mkdir(parents=True)
        (example / "inputs.json").write_text('{"sender": ')
        with unittest.mock.patch.object(fluent_tools, "INVENTORY", broken), \
                contextlib.redirect_stdout(io.StringIO()):
            code = fluent_tools.main(["--root", str(broken / "tools-and-skills"), "journey", "--protocol", "transfer",
                                      "--image", "ghcr.io/tx3-lang/tx3-fluent:sha-1ba8047", "--ref", "1" * 40,
                                      "--out", str(out), "--data", str(data), "--registrations", str(self.regs),
                                      "--date", DATE, "--", "false"])
        rec = inventory.load(out / "tools.json")
        self.assertEqual((code, rec["result"], rec["protocol"]), (1, "outstanding", "transfer"))
        self.assertEqual((rec["identity"]["operation"], rec["identity"]["network"]), ("transfer", "preprod"))
        self.assertTrue(rec["reason"].startswith("the journey failed: JSONDecodeError"), rec["reason"])

    def test_the_journey_sends_clock_inputs_fixed_at_its_date(self):
        out = self.dir / "evidence"
        with contextlib.redirect_stdout(io.StringIO()):
            fluent_tools.main(["--root", str(fluent_tools.DEFAULT_ROOT), "journey", "--protocol", "dano-clmm",
                               "--image", "ghcr.io/tx3-lang/tx3-fluent:sha-1ba8047", "--ref", "1" * 40,
                               "--out", str(out), "--data", str(self.dir / "data"),
                               "--registrations", str(self.regs), "--date", DATE, "--error", "offline", "--", "false"])
        inputs = inventory.load(out / "tools.json")["inputs"]
        slot = inventory.slot_at("preprod", DATE)
        self.assertEqual((inputs["since_slot"], inputs["until_slot"]), (slot - 120, slot + 240))
        self.assertIsInstance(inputs["current_epoch"], int)

    def test_resolver_error(self):
        t = transcript()
        step(t, "operation")["response"] = error_reply(
            {"code": "resolver_unavailable", "message": "the resolver for network preprod is unavailable"})
        rec, tx = self.evaluate(t)
        self.assertIsNone(tx)
        self.assertEqual(self.failed(rec), ["operation prepared"])
        self.store(rec)
        self.assertIn("tool error resolver_unavailable", self.row()["missing"][0])

    def test_insufficient_funds_actionable_and_opaque(self):
        for diagnostic, actionable in ((ACTIONABLE, True), (OPAQUE, False)):
            with self.subTest(diagnostic["message"]):
                rec, _ = self.evaluate(transcript(diagnostic))
                self.assertEqual(rec["diagnostic"]["message"], diagnostic["message"])
                self.assertEqual(rec["diagnostic"]["actionable"], actionable)
                self.assertEqual(rec["result"], "pass" if actionable else "outstanding")
        rec, _ = self.evaluate(TRANSCRIPT)  # as recorded: an unfunded sender reads as a resolver outage
        self.assertEqual(rec["diagnostic"]["code"], "resolver_unavailable")
        self.assertEqual(self.failed(rec), ["insufficient funds named with the shortfall and what to do"])

    def test_a_row_without_a_registration_is_outstanding_with_its_reason(self):
        spec = fluent_tools.build_spec(self.root, "strike-staking", self.regs, self.spec["fluent"])
        self.assertEqual(spec["missing"], "registration missing: no bundle for open-tx3/strike-staking "
                                          f"in deploy/hosted/registrations at {'1' * 40}")
        self.store(fluent_tools.base_record(spec, DATE, spec["missing"]), "strike-staking")
        self.store(self.evaluate()[0])
        rows = {pid: self.row(pid) for pid in ("strike-staking", "transfer", "sundaeswap-v3", "indigo")}
        self.assertEqual(rows["strike-staking"]["missing"], [spec["missing"]])
        self.assertEqual(rows["transfer"]["status"], "complete")
        self.assertIn("no registered repository", rows["sundaeswap-v3"]["missing"][0])
        self.assertEqual(rows["indigo"]["missing"], ["no journey record yet"])

    def test_two_concurrent_protocol_refreshes(self):
        outputs = {}
        for pid, rec in (("transfer", self.evaluate()), ("strike-staking", None)):
            out = self.dir / "out" / pid
            out.mkdir(parents=True)
            if rec is None:
                spec = fluent_tools.build_spec(self.root, pid, self.regs, self.spec["fluent"])
                rec = (fluent_tools.base_record(spec, DATE, spec["missing"]), None)
            (out / "tools.json").write_text(inventory.dump(rec[0]))
            outputs[pid] = out
        trees = []
        for order in (("transfer", "strike-staking"), ("strike-staking", "transfer")):
            root = self.dir / "-".join(order)
            shutil.copytree(self.root, root)
            args = ["--root", str(root), "ingest", *(str(outputs[pid]) for pid in order)]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(fluent_tools.main(args), 0)
            trees.append({str(p.relative_to(root)): p.read_text() for p in sorted(root.rglob("*")) if p.is_file()})
        self.assertEqual(trees[0], trees[1])
        evidence = sorted(k for k in trees[0] if k.startswith("evidence/"))
        self.assertEqual([k.split("/")[1] for k in evidence], ["strike-staking", "transfer"])


class Registry(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = MANIFEST if "/manifests/" in self.path else SKILL_TEXT.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/moved"):  # how tx3.land answers an unknown protocol page
            self.send_response(302)
            self.send_header("Location", "/ok")
        elif self.path.startswith("/slash") and not self.path.endswith("/"):
            self.send_response(301)
            self.send_header("Location", self.path + "/")
        else:
            self.send_response(200 if self.path.startswith(("/ok", "/slash")) else 404)
        self.end_headers()

    def log_message(self, *args):
        pass


class Links(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Pages)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "evidence" / "transfer").mkdir(parents=True)
        (self.root / "evidence" / "transfer" / "kept-tools.json").write_text("{}")

    def tearDown(self):
        self.tmp.cleanup()

    def readme(self, registry="/ok/registry", record="evidence/transfer/kept-tools.json"):
        (self.root / "README.md").write_text("\n".join([
            "| [Transfer](#transfer) | `open-tx3/transfer:0.1.1` | `transfer` | preprod | complete | - |",
            "| Field | Value |", "|---|---|",
            f"| registry | {self.base}{registry} |",
            f"| registration | {self.base}/ok/registration |",
            f"| self-hosting | {self.base}/ok/self-hosting |",
            "| hosted endpoint | https://fluent.example.invalid/mcp |",
            f"| journey record | {record} |",
            f"| run | {self.base}/ok/run |",
            f"| [2026-12-13T18:58:08Z]({record}) | 0.1.1 | pass |  |", ""]))

    def check(self):
        summary = self.root / "summary.md"
        with contextlib.redirect_stdout(io.StringIO()):
            code = fluent_tools.main(["--root", str(self.root), "links", "--summary", str(summary)])
        return code, summary.read_text()

    def test_it_checks_the_link_fields_and_records_not_anchors_or_the_mcp_endpoint(self):
        self.readme()
        links = fluent_tools.readme_links((self.root / "README.md").read_text())
        self.assertEqual(links, ["evidence/transfer/kept-tools.json"] + sorted(
            f"{self.base}/ok/{k}" for k in ("registry", "registration", "self-hosting", "run")))

    def test_every_link_answers(self):
        self.readme()
        code, summary = self.check()
        self.assertEqual(code, 0)
        self.assertIn("5 of 5 links answer.", summary)

    def test_a_dead_page_fails_the_check(self):
        self.readme(registry="/gone/registry")
        code, summary = self.check()
        self.assertEqual(code, 1)
        self.assertIn("4 of 5 links answer.", summary)
        self.assertIn(f"| {self.base}/gone/registry | broken: 404 |", summary.splitlines()[6], "broken links come first")

    def test_a_redirect_to_another_page_fails_the_check(self):
        self.readme(registry="/moved/registry")
        code, summary = self.check()
        self.assertEqual(code, 1)
        self.assertIn("4 of 5 links answer.", summary)
        self.assertIn(f"| {self.base}/moved/registry | broken: 302 redirect to {self.base}/ok |", summary)

    def test_a_redirect_to_the_same_page_answers(self):
        self.readme(registry="/slash/registry")
        code, summary = self.check()
        self.assertEqual(code, 0)
        self.assertIn(f"| {self.base}/slash/registry | 200 |", summary)

    def test_a_missing_record_fails_the_check(self):
        self.readme(record="evidence/transfer/lost-tools.json")
        code, summary = self.check()
        self.assertEqual(code, 1)
        self.assertIn("| evidence/transfer/lost-tools.json | broken: missing file |", summary)

    def test_a_readme_without_links_fails_the_check(self):
        (self.root / "README.md").write_text("# Empty\n")
        code, summary = self.check()
        self.assertEqual(code, 1)
        self.assertIn("No links found.", summary)


FAKE_SERVER = """import json, shutil, sys
# Replays a recorded MCP conversation: each request gets the next recorded answer, under its own id.
replies = [e["response"] for e in json.load(open(sys.argv[1]))]
shutil.copy("data/fluent.toml", sys.argv[2])
for line in sys.stdin:
    message = json.loads(line)
    if "id" in message:
        reply = dict(replies.pop(0), id=message["id"])
        print(json.dumps(reply), flush=True)
"""


@unittest.skipUnless(shutil.which("bash"), "journey 14 needs bash")
class Journey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Registry)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "trix").write_text("#!/usr/bin/env bash\necho 'trix 0.0.0 (offline fake)'\n")
        (self.dir / "trix").chmod(0o755)
        (self.dir / "fake.py").write_text(FAKE_SERVER)
        (self.dir / "transcript.json").write_text(json.dumps(transcript()))
        write_registrations(self.dir / "registrations", url=self.base)

    def tearDown(self):
        self.tmp.cleanup()

    def run_journey(self, protocol="transfer"):
        out = self.dir / "evidence"
        server = f"{sys.executable} {self.dir / 'fake.py'} {self.dir / 'transcript.json'} {self.dir / 'seen.toml'}"
        env = dict(os.environ, TX3_TRIX_PATH=str(self.dir / "trix"), TMPDIR=str(self.dir),
                   FLUENT_TOOLS_IMAGE="ghcr.io/tx3-lang/tx3-fluent:sha-1ba8047", FLUENT_TOOLS_PROTOCOL=protocol,
                   FLUENT_TOOLS_REF="1" * 40, FLUENT_TOOLS_COMMIT="1" * 40, FLUENT_TOOLS_OUT=str(out),
                   FLUENT_TOOLS_REGISTRATIONS=str(self.dir / "registrations"), FLUENT_TOOLS_SERVER=server,
                   FLUENT_TOOLS_IMAGE_DIGEST="ghcr.io/tx3-lang/tx3-fluent@sha256:" + "3" * 64,
                   FLUENT_TOOLS_RUN_URL=RUN_URL, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        done = subprocess.run(["bash", str(REPO / "run.sh"), "--journey", "14-fluent-tools"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        rec = inventory.load(out / "tools.json") if (out / "tools.json").exists() else None
        return done, rec

    def test_the_journey_records_a_passing_transfer(self):
        done, rec = self.run_journey()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual((rec["result"], rec["skill_digest"], rec["verification_url"]), ("pass", SKILL_DIGEST, RUN_URL))
        self.assertTrue((self.dir / "evidence" / rec["cbor"]).is_file())
        self.assertIn('registration = "transfer"\nprofile = "preprod"', (self.dir / "seen.toml").read_text())
        self.assertNotIn(inventory.public_trp("preprod")[1], json.dumps(rec), "the key never appears in a record")

    def test_a_protocol_without_a_registration_never_starts_fluent(self):
        done, rec = self.run_journey("strike-staking")
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue(rec["reason"].startswith("registration missing: no bundle for open-tx3/strike-staking"))
        self.assertFalse((self.dir / "seen.toml").exists())

    def test_without_an_image_it_skips_green(self):
        env = dict(os.environ, TX3_TRIX_PATH=str(self.dir / "trix"), TMPDIR=str(self.dir))
        env.pop("FLUENT_TOOLS_IMAGE", None)
        done = subprocess.run(["bash", str(REPO / "run.sh"), "--journey", "14-fluent-tools", "--verbose"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("FLUENT_TOOLS_IMAGE not set", done.stdout)


if __name__ == "__main__":
    unittest.main()
