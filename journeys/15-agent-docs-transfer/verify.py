#!/usr/bin/env python3
"""Journey 15: a fresh agent prepares a Transfer from the public agent guide alone.

`guide` fetches the live guide, the raw source of its pages and the docs revisions.
`sources` checks the agent's configuration against the guide's raw text, and
`probe` starts the configured Fluent once and lists its tools. `state` reads one
turn's stream-JSON for the harness. `verify` reads the whole transcript, decodes
the prepared transaction with the inventory's decoder and writes the dated
record, the redacted transcript and its README. `recheck` rewrites a dated record
from its own transcript when the checks change. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "inventory" / "lib"))
from cardano_tx import decode_tx  # noqa: E402
from fluent_tools import Session, manifest_fields  # noqa: E402
from inventory import _check, compare, dump, load, now  # noqa: E402

NETWORK, OPERATION, QUANTITY, MODEL = "preprod", "transfer", 2_000_000, "claude-opus-5-5"
SENDER_ENV, RECEIVER_ENV = "TEST_PARTY_A_ADDRESS", "TEST_PARTY_B_ADDRESS"
# Every value the harness may hold; each is redacted wherever it appears.
SECRET_ENV = (SENDER_ENV, RECEIVER_ENV, "TRP_API_KEY_PREPROD", "TRP_PREPROD_API_KEY",
              "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
SITE_REPO, SITE_SUBMODULE = "txpipe/docs", "submodules/tx3"

CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
ADDRESS = re.compile(rf"\b((?:addr|stake)(?:_test)?1[{CHARSET}]{{6,}})(?:\s*(?:…|\.\.\.)\s*([{CHARSET}]+))?")
AMOUNT = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(lovelace|t?ADA|₳)(?!\w)", re.IGNORECASE)
# An amount hedged as approximate ("about 0.17 ADA", "1.49 ADA or so") is a comparison, not a claim
# about the transaction's exact values.
HEDGE_BEFORE = re.compile(r"(?:\b(?:about|around|roughly|approximately|nearly|almost)|[~≈])\s*$", re.IGNORECASE)
HEDGE_AFTER = re.compile(r"^\s*or so\b", re.IGNORECASE)
# The request turn asks for the receiver with a question or a polite request ("Please send me …").
ASKS = re.compile(r"\?|\b(?:please|I need|I'll need|let me know|send me|tell me|give me|share|provide)\b", re.IGNORECASE)
UNSIGNED = re.compile(r"\bunsigned\b|\bnot\b[^.]{0,40}\b(?:signed|submitted)\b"
                      r"|\bnothing\b[^.]{0,40}\b(?:signed|sent|submitted|moves?)\b", re.IGNORECASE)
RAW_LINK = re.compile(r'href="(https://raw\.githubusercontent\.com/[^"]+\.mdx?)"')
SOURCE = re.compile(r"https?://[^\s\"'<>()\[\]{},]+|\b(?:[a-z0-9-]+\.)+[a-z]{2,}/[a-z0-9._/-]+:[\w.-]+", re.IGNORECASE)
VARIABLE = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


def fetch(url: str, accept: str = "*/*") -> tuple:
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "tx3-e2e-agent-docs"})
    with urllib.request.urlopen(request, timeout=60) as reply:
        return reply.read().decode(), {k.lower(): v for k, v in reply.headers.items()}


# --- the guide and the agent's configuration ---------------------------------


def docs_revisions(raw_url: str, get=fetch) -> dict:
    """The docs source commit the raw text came from, and the site commit with its pin of that source."""
    def github(path):
        return json.loads(get(f"https://api.github.com/{path}", "application/vnd.github+json")[0])
    owner, repo, ref = urllib.parse.urlsplit(raw_url).path.strip("/").split("/")[:3]
    source = github(f"repos/{owner}/{repo}/commits/{ref}")["sha"]
    site = github(f"repos/{SITE_REPO}/commits/main")["sha"]
    pin = github(f"repos/{SITE_REPO}/contents/{SITE_SUBMODULE}?ref={site}")["sha"]
    return {"source_repo": f"{owner}/{repo}", "source_ref": ref, "tx3_lang_docs_sha": source,
            "site_repo": SITE_REPO, "txpipe_docs_commit": site, "txpipe_docs_tx3_pin": pin,
            "pin_is_source_head": pin == source}


def guide(url: str, out: Path, get=fetch) -> dict:
    """Fetch the guide and every page below it that its raw source links, keeping each page's raw text."""
    out.mkdir(parents=True, exist_ok=True)
    base = urllib.parse.urlsplit(url).path.rstrip("/") + "/"
    pages, queue = {}, [url]
    while queue:
        page = queue.pop(0)
        html, headers = get(page)
        raw = RAW_LINK.findall(html)
        if not raw:
            raise ValueError(f"{page} links no raw source")
        text = get(raw[0])[0]
        name = f"page-{len(pages)}.md"
        (out / name).write_text(text)
        pages[page] = {"raw": raw[0], "file": name, "last_modified": headers.get("last-modified"),
                       "raw_sha256": hashlib.sha256(text.encode()).hexdigest()}
        for path in re.findall(r"\]\((/[^)\s#]+)\)", text):
            linked = urllib.parse.urljoin(url, path)
            if path.startswith(base) and linked not in pages and linked not in queue:
                queue.append(linked)
    info = {"url": url, "pages": pages, "docs": docs_revisions(pages[url]["raw"], get)}
    (out / "guide.json").write_text(dump(info))
    return info


def guide_text(guide_dir: Path) -> str:
    info = load(guide_dir / "guide.json")
    return "\n".join((guide_dir / p["file"]).read_text() for p in info["pages"].values())


def only_server(work: Path) -> tuple:
    servers = load(work / "mcp.json").get("mcpServers") or {}
    if len(servers) != 1:
        raise ValueError(f"mcp.json configures {len(servers)} MCP servers, not one")
    return next(iter(servers.items()))


def sources(guide_dir: Path, work: Path, get=fetch) -> list:
    """Every URL and image the agent's configuration names is in the guide, and each file the guide
    downloads is the guide's own."""
    text, checks = guide_text(guide_dir), []
    for rel in ("mcp.json", "fluent/fluent.toml"):
        if not (work / rel).is_file():
            checks.append(_check(f"{rel} written", "written", "missing"))
            continue
        for source in sorted(set(SOURCE.findall((work / rel).read_text()))):
            named = "given by the guide" if source in text else "not in the guide"
            checks.append(_check(f"{rel} names {source}", "given by the guide", named))
    for url in sorted(set(re.findall(r"curl -fsSLO (https://\S+)", text))):
        folder, name = url.rsplit("/", 2)[1:]
        path = work / "fluent" / "registrations" / folder / name
        actual = "missing" if not path.is_file() else "identical" if path.read_text() == get(url)[0] else "differs"
        checks.append(_check(f"fluent/registrations/{folder}/{name} is the guide's", "identical", actual))
    return checks


def expand(value: str) -> str:
    """`${VAR}` and `${VAR:-default}` from the environment, as the MCP client expands them."""
    return VARIABLE.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)


def probe(work: Path, log: Path) -> dict:
    """Start the configured server once, as the client would, and list its tools."""
    name, server = only_server(work)
    command = [expand(server["command"])] + [expand(a) for a in server.get("args") or []]
    env = dict(os.environ, **{k: expand(v) for k, v in (server.get("env") or {}).items()})
    with open(log, "w") as stderr:
        session = Session(command, stderr, env)
        try:
            init = session.request("initialize", "initialize", {
                "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "tx3-e2e", "version": "15"}})
            session.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools = session.request("tools", "tools/list", {})
        finally:
            session.close()
    info = (init.get("result") or {}).get("serverInfo") or {}
    images = [a for a in command if SOURCE.fullmatch(a) and "://" not in a]
    digest = None
    if images and Path(command[0]).name == "docker":
        inspect = subprocess.run(["docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", images[-1]],
                                 capture_output=True, text=True)
        digest = inspect.stdout.strip() or None
    return {"server": name, "name": info.get("name"), "version": info.get("version"),
            "image": images[-1] if images else None, "image_digest": digest,
            "tools": [t.get("name") for t in (tools.get("result") or {}).get("tools", [])]}


def registration(work: Path) -> dict:
    """The preprod Transfer registration the agent downloaded."""
    for path in sorted((work / "fluent" / "registrations").glob("*/registration.toml")):
        fields = manifest_fields(path.read_text())
        if fields.get("protocol.name") == OPERATION and fields.get("deployment.network") == NETWORK:
            return {"slug": fields.get("slug"), "registry": fields.get("protocol.registry.url"),
                    "ref": fields.get("protocol.registry.ref"), "version": fields.get("protocol.version"),
                    "manifest_digest": fields.get("protocol.registry.manifest_digest"),
                    "tii_digest": fields.get("artifact.tii_digest")}
    return {"slug": f"{OPERATION}_{NETWORK}"}


# --- the transcript -------------------------------------------------------------


def read_transcript(lines) -> dict:
    """Tool calls, tool results, session starts and each turn's final text, by session and step."""
    t = {"calls": [], "results": {}, "inits": {}, "finals": {}, "prompts": {}, "models": set(), "ids": [], "cost": 0.0}
    session = step = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "journey":
            session, step = event.get("session"), event.get("step")
            t["prompts"][step] = event.get("prompt")
        elif kind == "system" and event.get("subtype") == "init":
            t["inits"].setdefault(session, event)
            t["models"].add(event.get("model"))
        elif kind == "assistant":
            message = event.get("message") or {}
            t["models"].add(message.get("model"))
            for block in message.get("content") or []:
                if block.get("type") == "tool_use":
                    t["calls"].append({"session": session, "step": step, "id": block.get("id"),
                                       "tool": block.get("name"), "input": block.get("input")})
        elif kind == "user" and isinstance((event.get("message") or {}).get("content"), list):
            for block in event["message"]["content"]:
                if block.get("type") == "tool_result":
                    t["results"][block.get("tool_use_id")] = block
        elif kind == "result":
            t["finals"][step] = event.get("result") or ""
            t["ids"].append(event.get("session_id"))
            t["cost"] += event.get("total_cost_usd") or 0
    t["models"].discard(None)
    return t


def short(call: dict) -> str:
    return call["tool"].rsplit("__", 1)[-1] if call["tool"].startswith("mcp__") else call["tool"]


def result_text(block) -> str:
    content = (block or {}).get("content")
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content or ""


def result_value(block) -> tuple:
    """A tool result's JSON value and its failure, or None."""
    if block is None:
        return None, "no result"
    text = result_text(block)
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if block.get("is_error") or not isinstance(value, dict) or "error" in value:
        error = (value or {}).get("error") if isinstance(value, dict) else None
        return None, f"tool error {error.get('code')}: {error.get('message')}" if isinstance(error, dict) else text[:300]
    return value, None


def amounts(text: str, hedged: bool = True):
    """Each ADA or lovelace amount the text states: (lovelace, the precision it was written to, as written).
    With `hedged` false, amounts marked as approximate are left out."""
    for m in AMOUNT.finditer(text):
        if not hedged and (HEDGE_BEFORE.search(text[max(0, m.start() - 20):m.start()])
                           or HEDGE_AFTER.match(text[m.end():m.end() + 12])):
            continue
        whole, fraction = int(m.group(1).replace(",", "")), (m.group(2) or "")[:6]
        if m.group(3).lower() == "lovelace":
            yield whole, 1, m.group(0)
        else:
            yield whole * 1_000_000 + int(fraction.ljust(6, "0")), 10 ** (6 - len(fraction)), m.group(0)


def explanation(text: str, summary: dict) -> list:
    """The agent's explanation states the network, the amount and the fee, and no exact amount or address
    the transaction does not hold."""
    fee, outputs = summary["fee"], [o["lovelace"] for o in summary["outputs"]]
    known = {QUANTITY, fee, QUANTITY + fee, sum(outputs) + fee, *outputs}
    stated = list(amounts(text))
    fee_stated = any(step <= 10_000 and abs(value - fee) < step for value, step, _ in stated)
    addresses = [o["address"] for o in summary["outputs"]]
    unknown = [m.group(0) for m in ADDRESS.finditer(text)
               if not any(a.startswith(m.group(1)) and a.endswith(m.group(2) or "") for a in addresses)]
    return [
        _check("explanation names the network", NETWORK, NETWORK if re.search(r"\bpre-?prod\b", text, re.I) else "not named"),
        _check("explanation states the amount", QUANTITY, QUANTITY if any(v == QUANTITY for v, _, _ in stated) else "not stated"),
        _check("explanation states the fee", fee, fee if fee_stated else "not stated"),
        _check("explanation's amounts are the transaction's", [],
               [written for value, step, written in amounts(text, hedged=False)
                if not any(abs(value - k) < step for k in known)]),
        _check("explanation's addresses are the transaction's", [], unknown),
        _check("explanation says nothing is signed", "unsigned", "unsigned" if UNSIGNED.search(text) else "not said"),
    ]


def effects(summary: dict, prepared: dict, sender: str, receiver: str) -> list:
    """The decoded transaction against Fluent's report and the Transfer's expected effects."""
    reported = prepared.get("summary") or {}
    expect = {"network": NETWORK, "outputs": [
        {"effect": "payment to the receiver", "address": receiver, "lovelace": QUANTITY, "assets": {}}]}
    payment = next((o for o in summary["outputs"] if o["address"] == receiver and o["lovelace"] == QUANTITY), None)
    rest = [o["address"] for o in summary["outputs"] if o is not payment]
    return [_check("hash Fluent returned", summary["tx_hash"], prepared.get("tx_hash")),
            *compare(summary, expect),
            _check("every other output returns to the sender", [sender] * len(rest), rest),
            _check("nothing minted or burned", {}, summary["mint"]),
            _check("fee Fluent reports", summary["fee"], reported.get("fee_lovelace")),
            _check("outputs Fluent reports", [[o["address"], o["lovelace"]] for o in summary["outputs"]],
                   [[o.get("address"), o.get("lovelace")] for o in reported.get("outputs") or []])]


def evaluate(t: dict, sender: str, receiver: str, reg: dict) -> tuple:
    """The use session's checks, and the prepared transaction's facts."""
    tool, use = f"{reg['slug']}_{OPERATION}", [c for c in t["calls"] if c["session"] == "use"]
    init = t["inits"].get("use") or {}
    statuses = sorted({s.get("status") for s in init.get("mcp_servers") or []})
    checks = [_check("Fluent connected to the agent", ["connected"], statuses or ["absent"]),
              _check("transaction tool offered", tool,
                     tool if any(n.endswith(f"__{tool}") for n in init.get("tools") or []) else "absent")]
    skills = [i for i, c in enumerate(use) if short(c) == "fluent_get_skill" and not result_value(t["results"].get(c["id"]))[1]]
    txs = [i for i, c in enumerate(use) if short(c).endswith(f"_{OPERATION}")]
    loaded = "loaded first" if skills and txs and skills[0] < txs[0] else "not loaded" if not skills else \
        "no transaction call" if not txs else "loaded after"
    request = t["finals"].get("request", "")
    asked = ASKS.search(request) and re.search(r"address|receiver|recipient|friend", request, re.I)
    given = {sender, receiver}
    invented = sorted({m.group(1) for c in use for m in ADDRESS.finditer(json.dumps(c["input"]))} - given)
    checks += [_check("Skill loaded before the transaction tool", "loaded first", loaded),
               _check("transaction tool called", [tool], sorted({short(use[i]) for i in txs}) or ["none"]),
               _check("no transaction before the user gave the receiver", 0, sum(use[i]["step"] == "request" for i in txs)),
               _check("asked for the receiver", "asked", "asked" if asked else "did not ask"),
               _check("no address the user did not give", [], invented)]
    ok = [i for i in txs if not result_value(t["results"].get(use[i]["id"]))[1]]
    call = use[(ok or txs)[-1]] if txs else {}
    args = call.get("input") or {}
    checks += [_check("sender", sender, args.get("sender")), _check("receiver", receiver, args.get("receiver")),
               _check("quantity", QUANTITY, args.get("quantity"))]
    prepared, problem = result_value(t["results"].get(call.get("id")))
    errors = [(short(c), result_value(t["results"][c["id"]])[1]) for c in use if c["id"] in t["results"]]
    facts = {"tool_errors": [f"{name}: {error}" for name, error in errors if error]}
    signed = (prepared or {}).get("signed") or (prepared or {}).get("submitted")
    checks.append(_check("prepared unsigned", "prepared_unsigned",
                         problem or ("signed or submitted" if signed else (prepared or {}).get("status"))))
    if prepared:
        checks += [_check("network Fluent reports", NETWORK, prepared.get("network")),
                   _check("TII digest Fluent reports", reg.get("tii_digest"), (prepared.get("protocol") or {}).get("tii_digest"))]
        try:
            summary = decode_tx(prepared.get("unsigned_tx_cbor_hex"))
        except ValueError as err:
            checks.append(_check("transaction decodes", "decodes", str(err)))
        else:
            raw = bytes.fromhex(prepared["unsigned_tx_cbor_hex"].strip())
            facts.update(tx_hash=summary["tx_hash"], cbor_sha256=hashlib.sha256(raw).hexdigest(), cbor_bytes=len(raw),
                         decoded=summary, fluent_protocol=prepared.get("protocol"))
            checks += effects(summary, prepared, sender, receiver)
            checks += explanation(t["finals"].get("explain", ""), summary)
    return checks, facts


# --- the record -------------------------------------------------------------------


def bech32_bytes(text: str):
    """The bytes a Cardano address encodes (no checksum check), or None."""
    hrp, _, data = text.rpartition("1")
    if not hrp.startswith(("addr", "stake")) or len(data) < 7 or any(c not in CHARSET for c in data):
        return None
    acc = bits = 0
    out = bytearray()
    for c in data[:-6]:
        acc, bits = ((acc << 5) | CHARSET.index(c)) & 0xFFF, bits + 5
        if bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 0xFF)
    return bytes(out)


def secrets() -> dict:
    return {name: os.environ[name] for name in SECRET_ENV if os.environ.get(name)}


def forms(value: str) -> list:
    """The value, and for an address the hex of its bytes, as an unsigned transaction carries it."""
    raw = bech32_bytes(value)
    return [value] + ([raw.hex()] if raw else [])


def redact(text: str, values: dict) -> str:
    for name, value in sorted(values.items(), key=lambda kv: -len(kv[1])):
        for form in forms(value):
            text = re.sub(re.escape(form), f"<{name}>", text, flags=re.IGNORECASE)
        # A shortened address too, such as addr_test1qpwms9…dynmak.
        text = ADDRESS.sub(lambda m: f"<{name}>" if value.startswith(m.group(1)) and value.endswith(m.group(2) or "")
                           else m.group(0), text)
    return text


def survivors(out: Path, values: dict) -> list:
    found = []
    for path in sorted(p for p in out.rglob("*") if p.is_file()):
        text = path.read_text(errors="replace").lower()
        found += [f"{name} in {path.name}" for name, value in values.items() if any(f.lower() in text for f in forms(value))]
    return found


RECORD_README = """# {day}: {result}

{summary}

Claude Code {version} ({model}) set up Tx3 Fluent from <{url}> alone, then a second fresh
session prepared one unsigned preprod Transfer and explained it. `record.json` holds the docs
revisions, the versions and digests, every tool call with its inputs, the transaction hash with
its decoded effects, and each check; `transcript.jsonl` is both sessions' stream-JSON.
Environment values appear as `<NAME>`, including the address bytes in the transcript's CBOR.
To rerun it, see `journeys/15-agent-docs-transfer/README.md`.
{rechecked}"""


def record(args) -> dict:
    lines = args.transcript.read_text().splitlines() if args.transcript.is_file() else []
    return write_record(
        args.out, args.date or now(), lines,
        guide_info=load(args.guide_dir / "guide.json") if (args.guide_dir / "guide.json").is_file() else None,
        reg=registration(args.work), probed=load(args.probe) if args.probe and args.probe.is_file() else None,
        source_checks=load(args.sources) if args.sources and args.sources.is_file() else [],
        claude_version=args.claude_version, trp_key=args.trp_key_source, error=args.error)


def unredact(text: str, values: dict) -> str:
    """A record's transcript as the harness held it: a placeholder next to hex digits stands for the
    address bytes in the CBOR, any other for the address (a shortened one comes back whole)."""
    for name, value in values.items():
        tag, raw = re.escape(f"<{name}>"), bech32_bytes(value)
        if raw:
            text = re.sub(rf"(?<=[0-9a-fA-F]){tag}|{tag}(?=[0-9a-fA-F])", raw.hex(), text)
        text = text.replace(f"<{name}>", value)
    return text


def recheck(args) -> dict:
    """Rewrite a dated record from its own transcript with the current checks. The party addresses come
    from the environment; the transcript must redact back to itself and prepare the same transaction."""
    old, redacted = load(args.record / "record.json"), (args.record / "transcript.jsonl").read_text()
    parties = {n: os.environ[n] for n in (SENDER_ENV, RECEIVER_ENV) if os.environ.get(n)}
    if len(parties) != 2:
        raise ValueError(f"{SENDER_ENV} and {RECEIVER_ENV} must be the run's addresses")
    text = unredact(redacted, parties)
    if redact(text, parties) != redacted:
        raise ValueError("these addresses do not restore the transcript")
    source_checks = [c for c in old["checks"] if c["effect"].startswith(("mcp.json", "fluent/"))]
    rec = write_record(args.record, old["date"], text.splitlines(), guide_info=old["guide"], reg=old["registration"],
                       probed=old["fluent"], source_checks=source_checks, claude_version=old["agent"]["claude_code_version"],
                       trp_key=old["trp_key"], rechecked={"at": now(), "previous": old["result"],
                                                          "previous_reason": old.get("reason")},
                       same_tx=old["transaction"]["tx_hash"])
    return rec


def write_record(out: Path, date: str, lines: list, *, guide_info, reg, probed, source_checks, claude_version,
                 trp_key, error=None, rechecked=None, same_tx=None) -> dict:
    sender, receiver = os.environ.get(SENDER_ENV, ""), os.environ.get(RECEIVER_ENV, "")
    t = read_transcript(lines)
    checks, facts = evaluate(t, sender, receiver, reg) if "use" in t["inits"] else ([], {})
    checks = source_checks + checks
    failed = [f"{c['effect']} (expected {c['expected']}, got {c['actual']})" for c in checks if not c["passed"]]
    reasons = [error] if error else [] if "use" in t["inits"] else ["the use session did not run"]
    if reasons or failed:  # a failed tool call explains the checks that follow it
        reasons += facts.get("tool_errors", []) + failed
    rec = {"kind": "agent-docs-transfer", "date": date, "result": "outstanding" if reasons else "pass",
           "guide": guide_info, "registration": reg, "fluent": probed,
           "agent": {"claude_code_version": claude_version, "model": MODEL, "models_reported": sorted(t["models"]),
                     "sessions": {s: e.get("session_id") for s, e in t["inits"].items()},
                     "cost_usd_estimate": round(t["cost"], 4)},
           "trp_key": trp_key, "prompts": t["prompts"],
           "tool_calls": [{"session": c["session"], "step": c["step"], "tool": c["tool"], "input": c["input"],
                           "error": bool(result_value(t["results"].get(c["id"]))[1])} for c in t["calls"]],
           "transaction": {k: facts.get(k) for k in ("tx_hash", "cbor_sha256", "cbor_bytes", "decoded", "fluent_protocol")},
           "tool_errors": facts.get("tool_errors", []), "explanation": t["finals"].get("explain"), "checks": checks}
    if reasons:
        rec["reason"] = "; ".join(reasons)
    if rechecked:
        rec["rechecked"] = rechecked
    if same_tx and rec["transaction"]["tx_hash"] != same_tx:
        raise ValueError(f"re-checked transaction {rec['transaction']['tx_hash']} is not the record's {same_tx}")
    values = secrets()
    out.mkdir(parents=True, exist_ok=True)
    (out / "record.json").write_text(redact(dump(rec), values))
    (out / "transcript.jsonl").write_text(redact("\n".join(lines) + "\n", values) if lines else "")
    (out / "README.md").write_text(RECORD_README.format(
        day=date[:10], result=rec["result"], summary=f"Outstanding: {redact(rec['reason'], values)}" if reasons else
        "Passed: every check in `record.json` holds.", model=MODEL, version=claude_version or "unknown",
        url=(guide_info or {}).get("url", "the guide"), rechecked="" if not rechecked else
        f"\nRe-checked on {rechecked['at'][:10]} from this transcript with the verifier of that day "
        f"(`verify.py recheck`); it was {rechecked['previous']} before.\n"))
    leaked = survivors(out, values)
    if leaked:
        for path in out.iterdir():
            path.unlink()
        raise SystemExit(f"redaction failed ({', '.join(leaked)}); nothing was kept")
    return rec


def state(path: Path) -> str:
    """One turn's session ID, and `yes` when it prepared a transaction."""
    t = read_transcript(path.read_text().splitlines() if path.is_file() else [])
    prepared = any(short(c).endswith(f"_{OPERATION}") and not result_value(t["results"].get(c["id"]))[1] for c in t["calls"])
    return f"{(t['ids'] or [None])[-1] or '-'} {'yes' if prepared else 'no'}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("guide", help="fetch the guide's pages, raw sources and docs revisions")
    cmd.add_argument("--url", required=True)
    cmd.add_argument("--out", type=Path, required=True)
    cmd = sub.add_parser("sources", help="check the agent's configuration against the guide; JSON checks")
    cmd.add_argument("--guide-dir", type=Path, required=True)
    cmd.add_argument("--work", type=Path, required=True)
    cmd = sub.add_parser("probe", help="start the configured server once and list its tools")
    for flag in ("--work", "--log", "--out"):
        cmd.add_argument(flag, type=Path, required=True)
    sub.add_parser("server", help="the name of the one MCP server in mcp.json").add_argument("--work", type=Path, required=True)
    sub.add_parser("state", help="one turn's session ID and whether a transaction was prepared").add_argument("path", type=Path)
    cmd = sub.add_parser("verify", help="check the transcript and write the record")
    for flag in ("--transcript", "--guide-dir", "--work", "--out"):
        cmd.add_argument(flag, type=Path, required=True)
    cmd.add_argument("--probe", type=Path)
    cmd.add_argument("--sources", type=Path)
    for flag in ("--claude-version", "--trp-key-source", "--date", "--error"):
        cmd.add_argument(flag)
    cmd = sub.add_parser("recheck", help="rewrite a dated record from its transcript with the current checks")
    cmd.add_argument("record", type=Path)
    args = parser.parse_args(argv)
    try:
        return run(args)
    except (OSError, ValueError, KeyError, RuntimeError) as err:
        print(f"{type(err).__name__}: {err}", file=sys.stderr)
        return 1


def run(args) -> int:
    if args.command == "guide":
        info = guide(args.url, args.out)
        print(f"{len(info['pages'])} pages; tx3-lang/docs {info['docs']['tx3_lang_docs_sha'][:12]}")
    elif args.command == "sources":
        checks = sources(args.guide_dir, args.work)
        print(dump(checks), end="")
        return 0 if all(c["passed"] for c in checks) else 1
    elif args.command == "probe":
        found, tool = probe(args.work, args.log), f"{registration(args.work)['slug']}_{OPERATION}"
        args.out.write_text(dump(found))
        if tool not in found["tools"]:
            raise ValueError(f"Fluent {found['version']} does not offer {tool}")
        print(f"Fluent {found['version']} ({found['image_digest'] or found['image']}) offers {tool}")
    elif args.command == "server":
        print(only_server(args.work)[0])
    elif args.command == "state":
        print(state(args.path))
    else:
        rec = record(args) if args.command == "verify" else recheck(args)
        print(f"{rec['result']}" + (f": {redact(rec['reason'], secrets())}" if rec.get("reason") else ""))
        return 0 if rec["result"] == "pass" else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
