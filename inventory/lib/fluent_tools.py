#!/usr/bin/env python3
"""The tools-and-Skills inventory: each protocol's Fluent tools, checked from a clean client.

`journey` serves one protocol's reviewed registration from a released Tx3
Fluent over stdio, lists its tools, reads its skill, prepares the documented
operation and writes one dated record. `ingest` stores records under
`tools-and-skills/evidence/<protocol>/`; `render` joins them into `rows/` and
`README.md`; `links` checks that every link the README shows answers.
Standard library only, like `inventory.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cardano_tx import decode_tx  # noqa: E402
from inventory import (_check, add_record, at_time, compare, dump, fetch, joinable, load, now,  # noqa: E402
                       public_trp, records, sync, url_problem)

INVENTORY = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = INVENTORY / "tools-and-skills"
REGISTRATIONS = "deploy/hosted/registrations"
SKILL_MEDIA_TYPE = "application/tx3-skill+markdown"
MANIFEST_MEDIA_TYPE = "application/vnd.oci.image.manifest.v1+json"
# An insufficient-funds answer is actionable when it names an amount and what to do about it.
SHORTFALL = re.compile(r"\d[\d,._]*\s*(lovelace|ada|₳)", re.IGNORECASE)
REMEDY = re.compile(r"\b(fund|top up|deposit|lower|reduce|decrease|smaller)\b", re.IGNORECASE)


def manifest_fields(text: str) -> dict:
    """The `key = "value"` entries of a registration manifest, keyed `table.key`."""
    fields, table = {}, ""
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip()
        if line.startswith("[") and not line.startswith("[["):
            table = line.strip("[] ") + "."
        elif "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            fields[table + key.strip()] = value.strip().strip('"')
    return fields


def base_spec(proto: dict, fluent: dict) -> dict:
    """The identity the inventory names for a protocol, enough to write a record when nothing else loads."""
    scope, _, name = (proto.get("coordinate") or "/").partition("/")
    ident = {"scope": scope, "name": name, "version": proto.get("version"), "network": proto.get("network"),
             "operation": proto.get("operation")}
    return {"protocol": proto["id"], "identity": ident, "fluent": fluent}


def build_spec(root: Path, pid: str, registrations: Path, fluent: dict) -> dict:
    """The journey's input: the inventory's row, the reviewed registration serving it and the example.
    `missing` names why the row cannot run: no registration, or one for another version."""
    cfg = load(root / "protocols.json")
    proto = next(p for p in cfg["protocols"] if p["id"] == pid)
    spec = base_spec(proto, fluent)
    ident = spec["identity"]
    example = INVENTORY / "expect" / pid / proto["version"]
    spec.update(inputs=load(example / "inputs.json") if (example / "inputs.json").exists() else None,
                expect=load(example / "expect.json") if (example / "expect.json").exists() else None,
                diagnostic=cfg["diagnostic"] if cfg["diagnostic"]["protocol"] == pid else None)
    found = [(path.parent, manifest_fields(path.read_text()))
             for path in sorted(registrations.glob("*/registration.toml"))]
    found = [(bundle, f) for bundle, f in found if f"{f.get('protocol.scope')}/{f.get('protocol.name')}" == proto["coordinate"]]
    if not found:
        spec["missing"] = f"registration missing: no bundle for {proto['coordinate']} in {REGISTRATIONS} at {fluent['ref']}"
        return spec
    bundle, fields = found[0]
    spec["registration"] = {"path": f"{REGISTRATIONS}/{bundle.name}", "slug": fields.get("slug"),
                            "version": fields.get("protocol.version"), "url": fields.get("protocol.registry.url"),
                            "ref": fields.get("protocol.registry.ref")}
    ident.update(manifest_digest=fields.get("protocol.registry.manifest_digest"),
                 tii_digest=fields.get("artifact.tii_digest"))
    spec["tool"] = f"{fields.get('slug')}_{proto['network']}_{proto['operation']}"
    if fields.get("protocol.version") != proto["version"]:
        spec["missing"] = (f"stale version: the registration at {fluent['ref']} pins {fields.get('protocol.version')}, "
                           f"the inventory names {proto['version']}")
    return spec


def _get(url: str, accept: str = "*/*") -> bytes:
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "tx3-e2e-inventory"})
    with urllib.request.urlopen(request, timeout=60) as reply:
        return reply.read()


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def skill_layer(spec: dict, get=_get) -> tuple:
    """The skill layer of the pinned artifact, `(digest, text)`, each fetched blob checked by its digest."""
    reg, manifest_digest = spec["registration"], spec["identity"]["manifest_digest"]
    repo = reg["ref"].rsplit(":", 1)[0]
    manifest = get(f"{reg['url']}/v2/{repo}/manifests/{manifest_digest}", MANIFEST_MEDIA_TYPE)
    if _digest(manifest) != manifest_digest:
        raise ValueError(f"the registry served a manifest other than {manifest_digest}")
    layers = [layer for layer in json.loads(manifest).get("layers", []) if layer.get("mediaType") == SKILL_MEDIA_TYPE]
    if len(layers) != 1:
        raise ValueError(f"the artifact has {len(layers)} skill layers, not one")
    blob = get(f"{reg['url']}/v2/{repo}/blobs/{layers[0]['digest']}")
    if _digest(blob) != layers[0]["digest"]:
        raise ValueError(f"the registry served a skill other than {layers[0]['digest']}")
    return layers[0]["digest"], blob.decode()


def skill_body(text: str) -> str:
    """A skill layer's Markdown after its YAML frontmatter, as Fluent keeps it."""
    lines = text.splitlines(keepends=True)
    if lines and lines[0].rstrip("\r\n") == "---":
        for n, line in enumerate(lines[1:], 1):
            if line.rstrip("\r\n") == "---":
                return "".join(lines[n + 1:])
    return text


def served_body(markdown: str) -> str:
    """The served skill without the `## Deployments` section Fluent writes after its title."""
    return re.sub(r"(?ms)^## Deployments\n.*?(?=^## |\Z)", "", markdown, count=1)


def same_text(a: str, b: str) -> bool:
    """Equal up to the blank lines around the removed section."""
    return re.sub(r"\n{3,}", "\n\n", a).strip() == re.sub(r"\n{3,}", "\n\n", b).strip()


# --- the MCP conversation ----------------------------------------------------


class Session:
    """One MCP client over a server's stdin and stdout; every exchange lands in `transcript`."""

    def __init__(self, command, log, env=None, timeout=180):
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                     text=True, env=env)
        self.lines, self.timeout, self.next_id, self.transcript = queue.Queue(), timeout, 0, []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send(self, message):
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def request(self, step, method, params):
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        while True:
            try:
                line = self.lines.get(timeout=self.timeout)
            except queue.Empty:
                raise RuntimeError(f"Fluent did not answer {method} within {self.timeout}s") from None
            if line is None:
                raise RuntimeError(f"Fluent exited before answering {method}")
            reply = json.loads(line) if line.strip() else {}
            if reply.get("id") == self.next_id:
                self.transcript.append({"step": step, "method": method, "params": params, "response": reply})
                return reply

    def close(self):
        if self.proc.stdin:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def converse(spec: dict, session: Session) -> list:
    """Initialize, list the tools, read the skill and call the operation (and the diagnostic)."""
    try:
        session.request("initialize", "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                     "clientInfo": {"name": "tx3-e2e", "version": "14"}})
        session.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        session.request("tools", "tools/list", {})
        session.request("skill", "tools/call", {"name": "fluent_get_skill",
                                                "arguments": {"protocol": spec["registration"]["slug"]}})
        session.request("operation", "tools/call", {"name": spec["tool"], "arguments": spec["inputs"]})
        if spec.get("diagnostic"):
            unfunded = dict(spec["inputs"], **{spec["diagnostic"]["party"]: spec["diagnostic"]["address"]})
            session.request("diagnostic", "tools/call", {"name": spec["tool"], "arguments": unfunded})
    finally:
        session.close()
    return session.transcript


def tool_value(reply) -> tuple:
    """A tool call's JSON value and its failure (a tool error or a JSON-RPC error), or None."""
    if not isinstance(reply, dict) or not reply:
        return None, "no reply"
    if reply.get("error"):
        return None, f"JSON-RPC error {reply['error'].get('code')}: {reply['error'].get('message')}"
    result = reply.get("result") or {}
    value = result.get("structuredContent")
    if value is None:
        try:
            value = json.loads(result["content"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError):
            value = None
    if result.get("isError"):
        error = (value or {}).get("error") or {}
        return error, f"tool error {error.get('code')}: {error.get('message')}"
    return value, None


def evaluate(spec: dict, transcript: list, skill: tuple, date: str) -> tuple:
    """The dated record of one conversation, and the unsigned transaction hex when there is one."""
    replies = {entry["step"]: entry["response"] for entry in transcript}
    rec = base_record(spec, date)
    rec["skill_digest"] = skill[0]
    server = ((replies.get("initialize") or {}).get("result") or {}).get("serverInfo") or {}
    rec["fluent"]["server_version"] = server.get("version")
    checks = [_check("server", "tx3-fluent", server.get("name"))]
    listed = [t.get("name") for t in ((replies.get("tools") or {}).get("result") or {}).get("tools", [])]
    checks.append(_check("tool listed", spec["tool"], spec["tool"] if spec["tool"] in listed else "absent"))

    served, problem = tool_value(replies.get("skill"))
    protocol = (served or {}).get("protocol") or {}
    ident = spec["identity"]
    checks.append(_check("skill protocol", f"{ident['scope']}/{ident['name']}:{ident['version']}",
                         problem or f"{protocol.get('scope')}/{protocol.get('name')}:{protocol.get('version')}"))
    same = not problem and same_text(served_body((served or {}).get("markdown") or ""), skill_body(skill[1]))
    checks.append(_check("skill is the artifact's skill layer", skill[0], skill[0] if same else problem or "differs"))

    tx = summary = None
    prepared, problem = tool_value(replies.get("operation"))
    if problem:
        checks.append(_check("operation prepared", "prepared_unsigned", problem))
    else:
        prepared = prepared or {}
        try:
            summary = decode_tx(prepared.get("unsigned_tx_cbor_hex"))
            tx = prepared["unsigned_tx_cbor_hex"].strip()
        except ValueError as err:
            summary = None
            checks.append(_check("operation prepared", "an unsigned transaction", f"undecodable: {err}"))
    if summary:
        checks.append(_check("network Fluent resolved on", ident["network"], prepared.get("network")))
        checks.append(_check("hash Fluent returned", summary["tx_hash"], prepared.get("tx_hash")))
        checks += compare(summary, spec["expect"]) if spec.get("expect") else [
            _check("expected effects", "expect.json", "absent")]
        rec.update(tx_hash=summary["tx_hash"], cbor=f"cbor/{summary['tx_hash']}.hex", summary=summary)

    if spec.get("diagnostic"):
        error, problem = tool_value(replies.get("diagnostic"))
        text = json.dumps(error) if error else ""
        actionable = bool(error) and error.get("code") == "insufficient_funds" \
            and bool(SHORTFALL.search(text)) and bool(REMEDY.search(text))
        rec["diagnostic"] = {"inputs": dict(spec["inputs"], **{spec["diagnostic"]["party"]: spec["diagnostic"]["address"]}),
                             "code": (error or {}).get("code"), "message": (error or {}).get("message"),
                             "details": (error or {}).get("details"), "actionable": actionable}
        checks.append(_check("insufficient funds named with the shortfall and what to do", "actionable",
                             "actionable" if actionable else f"opaque: {problem or 'the call succeeded'}"))

    failed = [f"{c['effect']} (expected {c['expected']}, got {c['actual']})" for c in checks if not c["passed"]]
    rec["checks"] = checks
    rec["result"] = "outstanding" if failed else "pass"
    if failed:
        rec["reason"] = "; ".join(failed)
    return rec, tx


def base_record(spec: dict, date: str, reason=None) -> dict:
    rec = {"kind": "tools", "date": date, "protocol": spec["protocol"], "identity": spec["identity"], "fluent": spec["fluent"],
           "registration": spec.get("registration"), "tool_name": spec.get("tool"), "inputs": spec.get("inputs"),
           "result": "outstanding"}
    if spec["fluent"].get("run_url"):
        rec["verification_url"] = spec["fluent"]["run_url"]
    if reason:
        rec["reason"] = reason
    return rec


def fluent_config(spec: dict, data_root: str) -> str:
    """A stdio configuration that selects exactly the protocol's deployment on its network."""
    url = public_trp(spec["identity"]["network"])[0]
    return (f'[registrations]\ndir = "{data_root}/registrations"\n\n'
            f'[networks.{spec["identity"]["network"]}]\ntrp_url = "{url}"\ntrp_api_key_env = "TRP_API_KEY"\n\n'
            f'[auth]\nmode = "none"\n\n'
            f'[[selections]]\nregistration = "{spec["registration"]["slug"]}"\nprofile = "{spec["identity"]["network"]}"\n')


def journey(args, command) -> dict:
    """Run one protocol's journey and write its record (and CBOR) into `args.out`."""
    fluent = {"image": args.image, "image_digest": args.image_digest or None, "ref": args.ref,
              "commit": args.commit or None, "run_url": args.run_url or None}
    date, tx, spec = args.date or now(), None, None
    try:
        spec = build_spec(args.root, args.protocol, args.registrations, fluent)
        if spec["inputs"] is not None:  # clock inputs, and the effects naming them, fixed at this run
            spec = at_time(spec, date)
        if args.error or spec.get("missing"):
            rec = base_record(spec, date, args.error or spec["missing"])
        elif spec["inputs"] is None:
            rec = base_record(spec, date, f"no example inputs for {args.protocol} {spec['identity']['version']}")
        else:
            skill = skill_layer(spec)
            shutil.copytree(args.registrations, args.data / "registrations", dirs_exist_ok=True)
            (args.data / "fluent.toml").write_text(fluent_config(spec, args.data_root))
            env = dict(os.environ, TRP_API_KEY=public_trp(spec["identity"]["network"])[1])
            with open(args.data / "fluent.log", "w") as log:
                transcript = converse(spec, Session(command, log, env))
            if args.transcript:
                args.transcript.write_text(dump(transcript))
            rec, tx = evaluate(spec, transcript, skill, date)
    except Exception as err:  # noqa: BLE001 - every failure still leaves an outstanding record
        if spec is None:  # the example or a registration did not load: record what protocols.json names
            proto = next(p for p in load(args.root / "protocols.json")["protocols"] if p["id"] == args.protocol)
            spec = base_spec(proto, fluent)
        rec = base_record(spec, date, args.error or f"the journey failed: {type(err).__name__}: {err}")
    args.out.mkdir(parents=True, exist_ok=True)
    if tx and rec.get("cbor"):
        (args.out / "cbor").mkdir(exist_ok=True)
        (args.out / rec["cbor"]).write_text(tx + "\n")
    (args.out / "tools.json").write_text(dump(rec))
    return rec


# --- the join -----------------------------------------------------------------


def build_row(cfg: dict, proto: dict, stored: list) -> dict:
    fluent = cfg["fluent"]
    row = {k: proto.get(k) for k in ("id", "protocol", "coordinate", "version", "operation", "network")}
    row.update(registry_url=f"{cfg['registry_page']}{proto['coordinate']}" if proto.get("coordinate") else None,
               hosted_endpoint=fluent["hosted_endpoint"], status="outstanding", missing=[],
               history=[{"date": r.get("date"), "version": (r.get("identity") or {}).get("version"),
                         "result": "invalid" if "_invalid" in r else r.get("result"),
                         "reason": r.get("_invalid") or r.get("reason"), "file": r["_file"]} for r in stored])
    recs = joinable(stored)
    if proto.get("outstanding"):
        row["missing"].append(proto["outstanding"])
    elif not recs:
        row["missing"].append("no journey record yet")
    else:
        rec = recs[-1]
        ident, run = rec.get("identity") or {}, rec.get("fluent") or {}
        at = run.get("commit") or run.get("ref")
        reg = rec.get("registration") or {}
        row.update(manifest_digest=ident.get("manifest_digest"), tii_digest=ident.get("tii_digest"),
                   skill_digest=rec.get("skill_digest"), fluent_image=run.get("image"),
                   fluent_image_digest=run.get("image_digest"), fluent_ref=run.get("ref"), tool=rec.get("tool_name"),
                   registration_url=f"{fluent['repository']}/tree/{at}/{reg['path']}" if reg.get("path") else None,
                   self_hosting_url=f"{fluent['repository']}/blob/{at}/{fluent['self_hosting']}" if at else None,
                   journey={"file": rec["_file"], "date": rec.get("date"), "run_url": rec.get("verification_url")},
                   tx_hash=rec.get("tx_hash"), diagnostic=rec.get("diagnostic"))
        if ident.get("version") != proto["version"]:
            row["missing"].append(f"stale version: the latest journey ran {ident.get('version')}; "
                                  f"rerun it for {proto['version']}")
        ran = f"{ident.get('scope')}/{ident.get('name')}"
        if ran != proto.get("coordinate"):
            row["missing"].append(f"other package: the latest journey ran {ran}; "
                                  f"the inventory names {proto.get('coordinate')}")
        for key in ("operation", "network"):
            if ident.get(key) != proto[key]:
                row["missing"].append(f"other {key}: the latest journey ran {ident.get(key)}; "
                                      f"the inventory names {proto[key]}")
        tool = f"{reg.get('slug')}_{proto['network']}_{proto['operation']}"
        if (rec.get("tool_name") or rec.get("result") == "pass") and rec.get("tool_name") != tool:
            row["missing"].append(f"other tool: the latest journey called {rec.get('tool_name')}, not {tool}")
        if rec.get("result") != "pass":
            row["missing"].append(rec.get("reason") or f"result {rec.get('result', 'absent')}")
        else:
            fields = ("manifest_digest", "tii_digest", "skill_digest", "fluent_image", "fluent_image_digest",
                      "registration_url", "self_hosting_url")
            row["missing"] += [f"{k} missing" for k in fields if not row.get(k)]
            if not row["journey"]["run_url"]:
                row["missing"].append("run URL missing: the record is not from a dispatched run")
    row["status"] = "outstanding" if row["missing"] else "complete"
    return row


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_markdown(cfg: dict, rows: list) -> str:
    done = [r["protocol"] for r in rows if r["status"] == "complete"]
    out = [f"# {cfg['title']}", "",
           "<!-- Generated by `python3 inventory/lib/fluent_tools.py render` from `evidence/`. Do not edit. -->", "",
           cfg["summary"], "",
           f"Complete: {len(done)} of {len(rows)}" + (f" ({', '.join(done)})" if done else "") + ".", "",
           "| Protocol | Release | Operation | Network | Status | Journey |", "|---|---|---|---|---|---|"]
    for r in rows:
        release = f"`{r['coordinate']}:{r['version']}`" if r.get("coordinate") else "-"
        status = "complete" if r["status"] == "complete" else f"outstanding ({len(r['missing'])})"
        when = (r.get("journey") or {}).get("date") or "-"
        operation = f"`{r['operation']}`" if r["operation"] else "-"
        out.append(f"| [{r['protocol']}](#{r['id']}) | {release} | {operation} | {r['network'] or '-'} | {status} | {when} |")
    for r in rows:
        out += ["", f'<a id="{r["id"]}"></a>', f"## {r['protocol']}", ""]
        if r["missing"]:
            out += ["Outstanding:", ""] + [f"- {_cell(m)}" for m in r["missing"]] + [""]
        fields = [("registry", r.get("registry_url")), ("version", r.get("version")),
                  ("manifest digest", r.get("manifest_digest")), ("TII digest", r.get("tii_digest")),
                  ("skill layer digest", r.get("skill_digest")), ("tool", r.get("tool")),
                  ("Fluent image", r.get("fluent_image")), ("Fluent image digest", r.get("fluent_image_digest")),
                  ("registration", r.get("registration_url")), ("self-hosting", r.get("self_hosting_url")),
                  ("hosted endpoint", r.get("hosted_endpoint")), ("transaction (unsigned)", r.get("tx_hash")),
                  ("journey record", (r.get("journey") or {}).get("file")),
                  ("run", (r.get("journey") or {}).get("run_url"))]
        out += ["| Field | Value |", "|---|---|"] + [f"| {k} | {_cell(v)} |" for k, v in fields if v]
        if r.get("diagnostic"):
            d = r["diagnostic"]
            out += ["", f"Insufficient funds ({'actionable' if d['actionable'] else 'opaque'}): "
                        f"`{_cell(d.get('code'))}`: {_cell(d.get('message'))}"]
        if r["history"]:
            out += ["", "| Date | Version | Result | Diagnosis |", "|---|---|---|---|"]
            out += [f"| [{h['date']}]({h['file']}) | {h['version'] or '-'} | {h['result'] or '-'} | {_cell(h['reason'] or '')} |"
                    for h in r["history"]]
    return "\n".join(out + ["", "How to rerun a row: [journey 14](../../journeys/14-fluent-tools/README.md).", ""])


def render(root: Path, check: bool = False) -> int:
    cfg = load(root / "protocols.json")
    rows = [build_row(cfg, p, records(root, p["id"])) for p in cfg["protocols"]]
    files = {root / "rows" / f"{r['id']}.json": dump(r) for r in rows}
    files[root / "README.md"] = render_markdown(cfg, rows)
    return sync(root, files, check)


# The rendered fields whose value is a link; the hosted endpoint speaks MCP, not plain GET.
LINK_FIELDS = ("registry", "registration", "self-hosting", "run", "journey record")


def readme_links(text: str) -> list:
    """Every link the rendered inventory shows: its link fields and its Markdown links, without anchors."""
    fields = "|".join(re.escape(f) for f in LINK_FIELDS)
    found = re.findall(rf"(?m)^\| (?:{fields}) \| (.+?) \|$", text)
    found += re.findall(r"\]\(([^)#\s][^)\s]*)\)", text)
    return sorted(set(found))


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # urlopen then raises the 3xx as an HTTPError


_STAY = urllib.request.build_opener(_Stay)


def _same_page(url: str, target: str) -> bool:
    a, b = urllib.parse.urlsplit(url), urllib.parse.urlsplit(target)
    return a.netloc.lower() == b.netloc.lower() and a.path.rstrip("/") == b.path.rstrip("/")


def fetch_page(url: str, get=fetch) -> dict:
    """Whether a link answers with its own page. A redirect to another page is a dead link,
    because tx3.land sends an unknown protocol page to its index; a redirect to the same page
    (a trailing slash, http to https) is followed with `get`."""
    problem = url_problem(url)
    if problem:
        return {"status": problem, "ok": False}
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "tx3-e2e-inventory"})
        with _STAY.open(request, timeout=30) as reply:
            return {"status": reply.status, "ok": 200 <= reply.status < 300}
    except urllib.error.HTTPError as err:
        if not 300 <= err.code < 400:
            return {"status": err.code, "ok": False}
        target = urllib.parse.urljoin(url, err.headers.get("Location") or "")
        if _same_page(url, target):
            return get(target)
        return {"status": f"{err.code} redirect to {target}", "ok": False}
    except Exception as err:  # noqa: BLE001 - transport and protocol errors alike
        return {"status": f"{type(err).__name__}: {getattr(err, 'reason', None) or err}", "ok": False}


def check_links(readme: Path, get=fetch_page) -> list:
    """Each link of `readme` with whether it answers: http(s) links by GET, others as files beside it."""
    results = []
    for link in readme_links(readme.read_text()):
        if re.match(r"(?i)https?://", link):
            results.append(dict(link=link, **get(link)))
        else:
            exists = (readme.parent / link).is_file()
            results.append({"link": link, "status": "present" if exists else "missing file", "ok": exists})
    return results


def links_summary(results: list) -> str:
    """The link check as Markdown, broken links first, for the run's summary."""
    broken = [r for r in results if not r["ok"]]
    out = ["### Tools-and-Skills inventory links", "",
           f"{len(results) - len(broken)} of {len(results)} links answer." if results else "No links found.", ""]
    if results:
        out += ["| Link | Status |", "|---|---|"]
        out += [f"| {_cell(r['link'])} | {'broken: ' if not r['ok'] else ''}{_cell(r['status'])} |"
                for r in broken + [r for r in results if r["ok"]]]
    return "\n".join(out + [""])


def ingest(root: Path, pid: str, source: Path) -> None:
    for path in sorted(source.glob("*.json")):
        print(add_record(root, pid, load(path)).relative_to(root))
    for cbor in sorted(source.glob("cbor/*.hex")):
        target = root / "evidence" / pid / "cbor" / cbor.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cbor, target)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="tools-and-skills inventory directory")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("render", help="join records into rows and README.md").add_argument("--check", action="store_true")
    cmd = sub.add_parser("ingest", help="store journey output directories and render")
    cmd.add_argument("dirs", type=Path, nargs="+", help="each holds one journey's tools.json and cbor/")
    sub.add_parser("protocols", help="the ids a dispatch of `all` runs, as JSON")
    cmd = sub.add_parser("links", help="check that every link of the rendered README answers")
    cmd.add_argument("--summary", type=Path, help="also append the result as Markdown here")
    cmd = sub.add_parser("journey", help="run one protocol's journey; the server command follows --")
    for flag in ("--protocol", "--image", "--ref", "--out", "--data", "--registrations"):
        cmd.add_argument(flag, required=True, type=Path if flag in ("--out", "--data", "--registrations") else str)
    for flag in ("--image-digest", "--commit", "--run-url", "--date", "--error"):
        cmd.add_argument(flag, default=None)
    cmd.add_argument("--data-root", default="/data", help="where the server sees --data")
    cmd.add_argument("--transcript", type=Path, help="also write the MCP transcript here")
    argv = sys.argv[1:] if argv is None else argv
    command = argv[argv.index("--") + 1:] if "--" in argv else []
    args = parser.parse_args(argv[:argv.index("--")] if "--" in argv else argv)

    if args.command == "render":
        return render(args.root, args.check)
    if args.command == "protocols":
        print(json.dumps([p["id"] for p in load(args.root / "protocols.json")["protocols"] if not p.get("outstanding")]))
        return 0
    if args.command == "links":
        results = check_links(args.root / "README.md")
        for r in results:
            print(f"{'ok' if r['ok'] else 'BROKEN'} {r['status']} {r['link']}")
        if args.summary:
            with open(args.summary, "a") as summary:
                summary.write(links_summary(results))
        return 0 if results and all(r["ok"] for r in results) else 1
    if args.command == "ingest":
        known = [p["id"] for p in load(args.root / "protocols.json")["protocols"]]
        for folder in args.dirs:
            pid = load(folder / "tools.json").get("protocol")
            if pid not in known:
                raise SystemExit(f"{folder}: record for unknown protocol {pid!r}")
            ingest(args.root, pid, folder)
        return render(args.root)
    known = [p["id"] for p in load(args.root / "protocols.json")["protocols"] if not p.get("outstanding")]
    if args.protocol not in known:
        raise SystemExit(f"unknown protocol {args.protocol!r}; expected one of {', '.join(known)}")
    rec = journey(args, command)
    print(f"{args.protocol}: {rec['result']}" + (f" ({rec['reason']})" if rec.get("reason") else ""))
    return 0 if rec["result"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
