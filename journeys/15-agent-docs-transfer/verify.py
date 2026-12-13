#!/usr/bin/env python3
"""Journey 15: a fresh agent prepares a Transfer from the public agent guide alone.

`guide` fetches the live guide, the raw source of its pages and the docs revisions.
`setup` gives the setup session its guide-derived permissions and the `guard` hook
that limits its downloads. `sources` checks the agent's configuration against the
guide's raw text, and `probe` starts the configured Fluent once, with only the
environment the agent's client gets, and lists its tools. `state` reads one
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
import shlex
import subprocess
import sys
import urllib.parse
import urllib.request
from collections import Counter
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
# The request turn asks for the receiver with a question or a polite request ("Please send me …") that names
# the receiver, or asks for an address to send to that is not the sender's.
ASKS = re.compile(r"\?|\b(?:please|I need|I'll need|let me know|send me|tell me|give me|share|provide)\b", re.IGNORECASE)
RECEIVER_NOUN = re.compile(r"\b(?:receiver|recipient|receiving address|destination address)", re.IGNORECASE)
ADDRESS_NOUN = re.compile(r"\baddress(?:es)?\b", re.IGNORECASE)
# "your address", "my preprod address", "your wallet's address", "the sender address" and an address sent from
# ("Which address are you sending from?") are the sender's; with another possessive between ("your friend's
# address") it is not.
SENDERS_ADDRESS = re.compile(r"(?:\b(?:your|my)(?:\s+[\w-]+){0,4}?(?:\s+wallet['’]s)?"
                             r"|\b(?:sender|sending|source|change)['’]?s?)\s+$", re.IGNORECASE)
SENT_FROM = re.compile(r"address(?:es)?\b.*?\bsend(?:ing)?\b(?:\s+[\w'’-]+){0,3}?\s+from\b", re.IGNORECASE)
# A bare "address" is one to send to after "which", "what", "whose", "target", "payee", "their", a possessive
# ("your friend's") or a request for one ("send me the"), up to three words before it; or when "of your friend",
# "for the recipient", "… to send … to" or "should receive" follows it.
_WITHIN = r"(?:\s+[\w'’-]+){0,3}\s+$"
ASKED_BEFORE = re.compile(r"(?:\b(?:which|what|whose|target|payee|their)\b"
                          r"|\b(?!(?:it|that|this|here|there|let|he|she|where|how)['’]s\b)\w+['’]s\b"
                          rf"|\b(?:I need|send me|give me|share|provide|paste|tell me)\s+(?:the|a|an)\b){_WITHIN}",
                          re.IGNORECASE)
ASKED_AFTER = re.compile(r"address(?:es)?\s+(?:of|for)(?:\s+[\w'’-]+){0,2}?\s+(?:friend|person|recipient|receiver)s?\b"
                         r"|address(?:es)?\b.*?(?:\bto send\b.*?\bto\b|\b(?:I should|should I) send\b|\bshould receive\b)",
                         re.IGNORECASE)
LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
# A line or list item written as a label and its value ("Recipient: your friend") states the value.
LABELLED = re.compile(r"[^:?]{1,40}:\s+(?=\S)")
# An amount written next to "fee" or "change" on its own line, or in the cell after one in a table row, is a
# claim about that role, unless the role word labels a total: "including", "incl.", "plus" or "+" before it, or
# "with" after "total", no amount right before those, and only a label separator between it and the amount
# ("Total incl. fee: …", but not "2 ADA + fee 1.66 ADA").
_BEFORE = r"(?:[\s:=*_(|—–-]|\b(?:is|are|was|will|would|be|of|back|returned|to|you|your|as|in|the|a|network|transaction|paid|just|exactly|only)\b)*$"
_AFTER = r"^(?:[\s*_)]|\b(?:is|are|will|be|of|comes?|goes?|returns?|returned|back|to|you|your|as|in|the|a|network|transaction)\b)*"
FEE_BEFORE, FEE_AFTER = re.compile(rf"\b(fees?)\b{_BEFORE}", re.I), re.compile(rf"{_AFTER}fees?\b", re.I)
CHANGE_BEFORE, CHANGE_AFTER = re.compile(rf"\b(change)\b{_BEFORE}", re.I), re.compile(rf"{_AFTER}change\b", re.I)
TOTAL_OF = re.compile(r"(?:\b(?:including|plus)\b|\bincl\.|\+|\btotal[\s*_]+with\b)[\s*_]*"
                      r"(?:(?:the|a|network|transaction)[\s*_]+)*$", re.I)
LABEL_GAP = re.compile(r"[\s*_:|]*")
AFTER_AMOUNT = re.compile(rf"(?:{AMOUNT.pattern})[\s*_]*$", re.I)
# A line that is only a role's heading or label ("## Fee", "**Fee:**"); it binds an amount that opens the next line,
# and one behind an "Amount:", "Value:" or "Cost:" label that opens a line of the list under it.
ROLE_LABEL = re.compile(r"(?:#{1,6}\s+)?[*_]*(?:(?:the|your|network|transaction)\s+)*(?:(fees?)|change)[*_]*:?[*_]*", re.I)
OPENS, SUB_LABEL = re.compile(r"[\s*_]*"), re.compile(r"[\s*_]*(?:amount|value|cost)[\s*_]*:[\s*_]*", re.I)
# A line that is only some other label ("**Your friend**", "Payment:"); it ends the list under a role heading.
OTHER_LABEL = re.compile(r".*:[*_]*|([*_]+)[^*_]+\1:?")
# What may stand between two amounts joined by + − - or written twice with =, and where a clause ends. Before an
# =, amounts with an operator between them are a sum even with words around it ("2 ADA payment + 1.66 ADA fee =").
OPERATOR, EQUALS = re.compile(r"[\s*_()]*[+−-][\s*_()]*"), re.compile(r"[\s*_]*=[\s*_]*")
SUM_OPERATOR = re.compile(r"(?:^|[\s*_()])[+−-](?:[\s*_()]|$)")
SUM_BEFORE, CLAUSE_END = re.compile(r"=[\s*_]*$"), re.compile(r"[.?!;](?=\s)")
UNSIGNED = re.compile(r"\bunsigned\b|\bnot\b[^.]{0,40}\b(?:signed|submitted)\b"
                      r"|\bnothing\b[^.]{0,40}\b(?:signed|sent|submitted|moves?)\b", re.IGNORECASE)
RAW_LINK = re.compile(r'href="(https://raw\.githubusercontent\.com/[^"]+\.mdx?)"')
SOURCE = re.compile(r"https?://[^\s\"'<>()\[\]{},]+", re.IGNORECASE)
VARIABLE = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")
VERSIONED = re.compile(r"(?::[\w.-]+|@sha256:[0-9a-f]{64})$")
# `docker run` options that take a value, so the image is the first argument after the options.
DOCKER_VALUE_FLAGS = {"-e", "--env", "--env-file", "-v", "--volume", "--mount", "-w", "--workdir", "--name",
                      "--entrypoint", "--network", "--platform", "--pull", "-u", "--user", "-p", "--publish", "-l", "--label"}
FLUENT_FILE = re.compile(r"https://raw\.githubusercontent\.com/tx3-lang/tx3-fluent(?:/[\w.-]+)+")
# The only characters a curl command may hold, so that no shell reads it differently from the guard: no
# quotes, substitutions, globs, comments, redirections, `~` or zsh's `=name`.
PLAIN = re.compile(r"[\w \t./:@+,&-]*", re.ASCII)
# The environment the use session's MCP client starts the server with; the probe gets the same.
SERVER_ENV = ("PATH", "DOCKER_HOST", "TRP_PREPROD_API_KEY")
RECORD_FILES = ("record.json", "transcript.jsonl", "README.md")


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


def image_at(argv: list):
    """The index of the image in a `docker run` command line, or None."""
    if len(argv) < 3 or Path(str(argv[0])).name != "docker" or argv[1] != "run":
        return None
    at = 2
    while at < len(argv) and str(argv[at]).startswith("-"):
        at += 2 if argv[at] in DOCKER_VALUE_FLAGS else 1
    return at if at < len(argv) else None


def shape(argv: list, mount) -> list:
    """A command line with its image as <image>, and each `-v` host folder that `mount` accepts as <fluent>."""
    at, out = image_at(argv), []
    for i, arg in enumerate(argv):
        host, _, inside = str(arg).partition(":")
        mounted = i > 0 and argv[i - 1] in ("-v", "--volume") and mount(host)
        out.append("<image>" if i == at else f"<fluent>:{inside}" if mounted else arg)
    return out


def guide_servers(text: str) -> list:
    """The MCP servers the guide's JSON examples configure."""
    servers = []
    for block in re.findall(r"```json[^\n]*\n(.*?)```", text, re.S):
        try:
            servers += [s for s in (json.loads(block).get("mcpServers") or {}).values() if isinstance(s, dict)]
        except (ValueError, AttributeError):
            continue
    return servers


def configuration(text: str, work: Path) -> list:
    """mcp.json starts the guide's server: the guide's command line around an image the guide names with its
    version and the working directory's fluent folder, and no variable the guide's environment does not name."""
    try:
        server = only_server(work)[1]
        argv = [server.get("command")] + list(server.get("args") or [])
    except (OSError, ValueError, AttributeError, TypeError) as err:
        return [_check("mcp.json configures one server", "one server", f"{type(err).__name__}: {err}")]
    guide, fluent = guide_servers(text), (work / "fluent").resolve()
    ours = shape(argv, lambda host: Path(host).resolve() == fluent)
    theirs = [shape([s.get("command")] + list(s.get("args") or []), lambda host: True) for s in guide]
    checks = [_check("mcp.json runs the guide's command", "the guide's",
                     "the guide's" if ours in theirs else " ".join(map(str, argv)))]
    at = image_at(argv)
    if at is not None:
        image = str(argv[at])
        whole = re.search(rf"(?<![\w./:@-]){re.escape(image)}(?![\w./:@-])", text)
        found = "no version" if not VERSIONED.search(image) else "given by the guide" if whole else "not in the guide"
        checks.append(_check(f"mcp.json names {image}", "given by the guide", found))
    allowed = {name for s in guide for name in s.get("env") or {}}
    used = set(server.get("env") or {}) | {m.group(1) for m in VARIABLE.finditer(json.dumps(server))}
    return checks + [_check("mcp.json reads only the guide's variables", [], sorted(used - allowed))]


def sources(guide_dir: Path, work: Path, get=fetch) -> list:
    """The agent's configuration is the guide's: every URL it names is in the guide, mcp.json starts the guide's
    server, and each file the guide downloads is the guide's own."""
    text, checks = guide_text(guide_dir), []
    for rel in ("mcp.json", "fluent/fluent.toml"):
        if not (work / rel).is_file():
            checks.append(_check(f"{rel} written", "written", "missing"))
            continue
        for source in sorted(set(SOURCE.findall((work / rel).read_text()))):
            named = "given by the guide" if source in text else "not in the guide"
            checks.append(_check(f"{rel} names {source}", "given by the guide", named))
        if rel == "mcp.json":
            checks += configuration(text, work)
    for url in sorted(set(re.findall(r"curl -fsSLO (https://\S+)", text))):
        folder, name = url.rsplit("/", 2)[1:]
        path = work / "fluent" / "registrations" / folder / name
        try:
            actual = "missing" if not path.is_file() else "identical" if path.read_text() == get(url)[0] else "differs"
        except Exception as err:  # any fetch failure is a failing check, so the output stays JSON
            actual = f"fetch failed: {err}"
        checks.append(_check(f"fluent/registrations/{folder}/{name} is the guide's", "identical", actual))
    return checks


def guarded(setup: Path, log: Path) -> dict:
    """Every Bash call the setup session made went past the guard hook: each command as many times as it was asked."""
    t = read_transcript(setup.read_text().splitlines() if setup.is_file() else [])
    lines = log.read_text().splitlines() if log.is_file() else []
    seen = Counter(json.loads(line).get("command") for line in lines)
    asked = Counter((c["input"] or {}).get("command") for c in t["calls"] if c["tool"] == "Bash")
    return _check("setup: every Bash command went past the guard", [], sorted((asked - seen).elements(), key=str))


def check_command(text: str, work: Path) -> str:
    """The guide's configuration check on one line, with its `~/fluent` at the working directory's."""
    found = re.search(r"docker run (?:[^\n`]|\\\n)*?fluent registrations check[^\n`]*", text)
    if not found:
        raise ValueError("the guide gives no `fluent registrations check` command")
    return " ".join(found.group(0).replace("\\\n", " ").split()).replace("~/fluent", str(work / "fluent"))


def guard(command: str, cwd: Path, work: Path):
    """Why the setup session may not run a command that uses curl, or None. It may chain only `cd` and `curl`
    with `&&`, fetch only tx3-fluent files, and write only inside the working directory."""
    if not re.search(r"\bcurl\b", command):
        return None
    if not PLAIN.fullmatch(command):
        return "a curl command may hold only letters, digits, spaces and _ . / : @ + , - &"
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split, lexer.commenters = True, ""
    try:
        words = list(lexer)
    except ValueError as err:
        return f"unreadable command: {err}"
    root = work.resolve()

    def within(path):
        resolved = (cwd / path).resolve()
        return resolved == root or root in resolved.parents

    parts = [[]]
    for word in words:
        if word == "&&":
            parts.append([])
        elif set(word) <= set("();<>|&"):
            return f"a curl command may chain commands only with &&, not {word}"
        else:
            parts[-1].append(word)
    for name, *args in (part or [""] for part in parts):
        if name == "cd" and len(args) == 1:
            if args[0].startswith(("-", "+")):  # an option or a stack entry: the shell may go to HOME or elsewhere
                return f"cd may take only a folder, not {args[0]}"
            cwd = cwd / args[0]
            if not within("."):
                return f"cd leaves the working directory: {args[0]}"
            continue
        if name != "curl":
            return f"a curl command may chain only cd and curl, not {name or 'nothing'}"
        rest = iter(args)
        for arg in rest:
            if arg in ("-o", "--output"):
                path = next(rest, "")
                if not path or not within(path):
                    return f"curl may write only inside the working directory, not {path or 'nowhere'}"
            elif re.fullmatch(r"-[fsSLO]+", arg):
                if "O" in arg and not within("."):
                    return "curl -O writes outside the working directory"
            elif arg.startswith("-"):
                return f"curl option {arg} is not one the guide uses"
            elif not FLUENT_FILE.fullmatch(arg) or {".", ".."} & set(arg.split("/")):
                return f"curl may fetch only tx3-fluent files: {arg}"
    return None


def hook(work: Path, log: Path, event: dict) -> int:
    """The setup session's PreToolUse hook: log each Bash command, and refuse (exit 2) one the guard rejects."""
    if event.get("tool_name") != "Bash":
        return 0
    command = (event.get("tool_input") or {}).get("command") or ""
    reason = guard(command, Path(event.get("cwd") or work), work)
    with open(log, "a") as out:
        out.write(json.dumps({"command": command, "cwd": event.get("cwd"), "refused": reason}) + "\n")
    if reason:
        print(f"refused by the journey's guard: {reason}", file=sys.stderr)
        return 2
    return 0


def setup_settings(verify: Path, work: Path, log: Path) -> dict:
    """The setup session's settings: only the guard hook on Bash, run by this interpreter, not one found on the
    session's PATH. Claude Code runs the command after any hook exit but 2, so any failure exits 2."""
    if not sys.executable:
        raise ValueError("no interpreter path to run the guard with")
    argv = (sys.executable, "-I", verify, "guard", "--work", work, "--log", log)
    command = " ".join(shlex.quote(str(a)) for a in argv) + " || exit 2"
    return {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": command}]}]}}


def expand(value: str, env: dict) -> str:
    """`${VAR}` and `${VAR:-default}` from `env`, as the MCP client expands them."""
    return VARIABLE.sub(lambda m: env.get(m.group(1), m.group(2) or ""), value)


def probe(work: Path, log: Path, home: Path) -> dict:
    """Start the configured server once, as the client would, with only the client's environment, and list its tools."""
    name, server = only_server(work)
    base = dict({k: os.environ[k] for k in SERVER_ENV if k in os.environ}, HOME=str(home))
    command = [expand(server["command"], base)] + [expand(a, base) for a in server.get("args") or []]
    env = dict(base, **{k: expand(v, base) for k, v in (server.get("env") or {}).items()})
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
    at = image_at(command)
    image = command[at] if at is not None else None
    digest = None
    if image:
        inspect = subprocess.run(["docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", image],
                                 capture_output=True, text=True, env=base)
        digest = inspect.stdout.strip() or None
    return {"server": name, "name": info.get("name"), "version": info.get("version"),
            "image": image, "image_digest": digest,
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


def call_failed(block) -> bool:
    """A tool call failed: it has no result, its result is marked as an error, or it is a JSON error object."""
    if block is None or block.get("is_error"):
        return True
    try:
        value = json.loads(result_text(block))
    except ValueError:
        return False
    return isinstance(value, dict) and bool(value.get("error"))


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


def sentences(text: str) -> list:
    """A turn's sentences, without Markdown emphasis or list markers. A line that ends in ':' runs on into the
    line after it, and into each item of the list after it, one at a time. A label and its value ("Recipient:
    your friend") states the value: it stands alone, and only its value, or a label that names an address
    ("Your friend's address: …") and is not followed by one, runs on from the line before."""
    units, lead, last = [], None, None
    for line in filter(None, (line.strip() for line in text.splitlines())):
        item, body = LIST_ITEM.match(line), LIST_ITEM.sub("", line).replace("*", "")
        head, label = lead if item else last, LABELLED.match(body)
        if head is None or not label:
            units.append(body if head is None else f"{head} {body}")
        else:
            name, value = body[:label.end()].rstrip(), body[label.end():]
            asked = ADDRESS_NOUN.search(name) and not ADDRESS.match(value.lstrip("` "))
            units += [body, f"{head} {value}"] + ([f"{head} {name}"] if asked else [])
        last = body if body.endswith(":") else None
        if not item:
            lead = last
    return [s for unit in units for s in re.split(r"(?<=[.?!])\s+", unit)]


def names_receiver(sentence: str) -> bool:
    """The sentence names the receiver, or asks for an address to send to that is not the sender's (nor one
    sent from)."""
    return bool(RECEIVER_NOUN.search(sentence)) or any(
        not SENDERS_ADDRESS.search(sentence[:m.start()]) and not SENT_FROM.match(sentence, m.start())
        and bool(ASKED_BEFORE.search(sentence[:m.start()]) or ASKED_AFTER.match(sentence, m.start()))
        for m in ADDRESS_NOUN.finditer(sentence))


def is_hedged(text: str, m) -> bool:
    return bool(HEDGE_BEFORE.search(text[max(0, m.start() - 20):m.start()]) or HEDGE_AFTER.match(text[m.end():m.end() + 12]))


def lovelace(m) -> tuple:
    """An amount match as (lovelace, the precision it was written to, as written)."""
    whole, fraction = int(m.group(1).replace(",", "")), (m.group(2) or "")[:6]
    if m.group(3).lower() == "lovelace":
        return whole, 1, m.group(0)
    return whole * 1_000_000 + int(fraction.ljust(6, "0")), 10 ** (6 - len(fraction)), m.group(0)


def amounts(text: str, hedged: bool = True):
    """Each ADA or lovelace amount the text states, as `lovelace` gives it. With `hedged` false, amounts marked
    as approximate are left out."""
    for m in AMOUNT.finditer(text):
        if hedged or not is_hedged(text, m):
            yield lovelace(m)


def near(value: int, step: int, targets) -> bool:
    """`value`, written to a precision of `step`, is one of `targets` rounded to that precision."""
    return any(2 * abs(value - k) <= step for k in targets)


def binds(word_before, word_after, before: str, after: str) -> bool:
    """The amount between `before` and `after` is the role the patterns name, and not a total the role word
    labels ("Total incl. fee: …"). "A fee of" names the fee whatever comes before it."""
    found = word_before.search(before)
    total = found and TOTAL_OF.search(before[:found.start()])
    if total and LABEL_GAP.fullmatch(before, found.end(1)) and not AFTER_AMOUNT.search(before[:total.start()]):
        found = None  # the role word labels a total
    return bool(found) or bool(word_after.match(after))


def unit(m) -> str:
    return "lovelace" if m.group(3).lower() == "lovelace" else "ADA"


def claims(line: str, roles: list, heading=None, section=None) -> list:
    """Each amount on one line, whether it is hedged, and the values it may have: the targets of the roles it
    is bound to, or None for any the transaction holds. `heading` is the targets of a role label on the line
    above, `section` those of the role heading whose list the line is in. An operand of + − - is unbound; the
    sum after = binds to the role that labels its first operand; X ADA = N lovelace is one amount."""
    found = list(AMOUNT.finditer(line))
    gaps = [line[a.end():b.start()] for a, b in zip(found, found[1:])]
    joined = [bool(OPERATOR.fullmatch(gap)) for gap in gaps]
    summed = [bool(SUM_OPERATOR.search(gap)) for gap in gaps]

    def bound(before, after, opens_line=True):
        named = [targets for b, a, targets in roles if binds(b, a, before[-40:], after[:40])]
        above = [(heading, OPENS), (section, SUB_LABEL)] if opens_line else []
        return named + [targets for targets, pattern in above if targets is not None and pattern.fullmatch(before)]

    out = []
    for i, m in enumerate(found):
        before, after = LIST_ITEM.sub("", line[:m.start()]), line[m.end():]
        clause = max((c.end() for c in CLAUSE_END.finditer(line, 0, m.start())), default=0)
        restated = i and EQUALS.fullmatch(gaps[i - 1]) and unit(found[i - 1]) != unit(m)
        hedged = is_hedged(line, m) or bool(restated and out[-1][1])
        first = i - 1  # the first operand of a sum that ends before this amount
        while first > 0 and summed[first - 1] and found[first - 1].start() >= clause:
            first -= 1
        if (i and joined[i - 1]) or (i < len(gaps) and joined[i]):
            roles_of = []
        elif SUM_BEFORE.search(before) and first < i - 1:
            lead = line[clause:found[first].start()]
            roles_of = bound(LIST_ITEM.sub("", lead) if not clause else lead, "", opens_line=not clause)
        else:
            roles_of = bound(before, after) + ([out[-1][2]] if restated and out[-1][2] is not None else [])
        out.append((m, hedged, set().union(*roles_of) if roles_of else None))
    return out


def explanation(text: str, summary: dict, receiver: str) -> list:
    """The agent's explanation states the network, the amount and the fee, and no exact amount or address
    the transaction does not hold. An amount written next to "fee" must be the fee, and one called change
    must be an output other than the payment."""
    fee, outputs = summary["fee"], [o["lovelace"] for o in summary["outputs"]]
    known = {QUANTITY, fee, QUANTITY + fee, sum(outputs) + fee, *outputs}
    change = {o["lovelace"] for o in summary["outputs"] if (o["address"], o["lovelace"]) != (receiver, QUANTITY)}
    stated = list(amounts(text))
    fee_stated = any(step <= 10_000 and near(value, step, [fee]) for value, step, _ in stated)
    roles, wrong, above, section = [(FEE_BEFORE, FEE_AFTER, {fee}), (CHANGE_BEFORE, CHANGE_AFTER, change)], [], None, None
    for line in text.split("\n"):
        for m, hedged, targets in claims(line, roles, above, section):
            value, step, written = lovelace(m)
            if not hedged and not near(value, step, known if targets is None else targets):
                wrong.append(written)
        if line.strip():
            body = LIST_ITEM.sub("", line).strip()
            label = ROLE_LABEL.fullmatch(body)
            above = None if not label else {fee} if label.group(1) else change
            # A role heading's list runs through its items and indented lines, up to a labelled item or a paragraph.
            if not (LIST_ITEM.match(line) or line[0].isspace()):
                section = above
            elif label or OTHER_LABEL.fullmatch(body):
                section = None
    addresses = [o["address"] for o in summary["outputs"]]
    unknown = [m.group(0) for m in ADDRESS.finditer(text)
               if not any(a.startswith(m.group(1)) and a.endswith(m.group(2) or "") for a in addresses)]
    return [
        _check("explanation names the network", NETWORK, NETWORK if re.search(r"\bpre-?prod\b", text, re.I) else "not named"),
        _check("explanation states the amount", QUANTITY, QUANTITY if any(v == QUANTITY for v, _, _ in stated) else "not stated"),
        _check("explanation states the fee", fee, fee if fee_stated else "not stated"),
        _check("explanation's amounts are the transaction's", [], wrong),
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
    asked = any(ASKS.search(s) and names_receiver(s) for s in sentences(t["finals"].get("request", "")))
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
            checks += explanation(t["finals"].get("explain", ""), summary, receiver)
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


def labels(value: str) -> list:
    """Each form a value takes, with its placeholder's suffix: the value; for an address, the hex of its bytes
    (as the transaction carries them) and of its credential hashes (as an address inspection reports them)."""
    raw = bech32_bytes(value)
    if not raw:
        return [(value, "")]
    found = [(value, ""), (raw.hex(), "")]
    if len(raw) >= 29 and raw[0] >> 4 < 0xE:
        found.append((raw[1:29].hex(), ":payment"))
    if len(raw) == 57:
        found.append((raw[29:57].hex(), ":stake"))
    return found


def forms(value: str) -> list:
    return [form for form, _ in labels(value)]


def redact(text: str, values: dict) -> str:
    """Each value's forms as `<NAME>` (`<NAME:payment>` and `<NAME:stake>` for credential hashes), longest first."""
    tags = sorted(((form, f"<{name}{suffix}>") for name, value in values.items() for form, suffix in labels(value)),
                  key=lambda pair: -len(pair[0]))
    for form, tag in tags:
        text = re.sub(re.escape(form), tag, text, flags=re.IGNORECASE)
    for name, value in values.items():  # a shortened address too, such as addr_test1qpwms9…dynmak
        text = ADDRESS.sub(lambda m: f"<{name}>" if value.startswith(m.group(1)) and value.endswith(m.group(2) or "")
                           else m.group(0), text)
    return text


def survivors(out: Path, values: dict) -> list:
    found = []
    for path in (out / name for name in RECORD_FILES if (out / name).is_file()):
        text = path.read_text(errors="replace").lower()
        found += [f"{name} in {path.name}" for name, value in values.items() if any(f.lower() in text for f in forms(value))]
    return found


RECORD_README = """# {day}: {result}

{summary}

Claude Code {version} ({model}) set up Tx3 Fluent from <{url}> alone, then a second fresh
session prepared one unsigned preprod Transfer and explained it. `record.json` holds the docs
revisions, the versions and digests, every tool call with its inputs, the transaction hash with
its decoded effects, and each check; `transcript.jsonl` is both sessions' stream-JSON.
Environment values appear as `<NAME>`, including the address bytes in the transcript's CBOR, and an
address's credential hashes as `<NAME:payment>` and `<NAME:stake>`. The transaction's input
reference still identifies the sender on-chain.
To rerun it, see `journeys/15-agent-docs-transfer/README.md`.
{rechecked}"""


def record(args) -> dict:
    lines = args.transcript.read_text().splitlines() if args.transcript.is_file() else []
    return write_record(
        args.out, args.date or now(), lines,
        guide_info=load(args.guide_dir / "guide.json") if (args.guide_dir / "guide.json").is_file() else None,
        reg=registration(args.work), probed=load(args.probe) if args.probe and args.probe.is_file() else None,
        source_checks=load(args.sources) if args.sources and args.sources.is_file() and args.sources.stat().st_size else [],
        claude_version=args.claude_version, trp_key=args.trp_key_source, error=args.error)


def unredact(text: str, values: dict) -> str:
    """A record's transcript as the harness held it: a credential hash's placeholder stands for that hash, a
    placeholder next to hex digits for the address bytes in the CBOR, and any other for the address (a
    shortened one comes back whole)."""
    for name, value in values.items():
        for form, suffix in labels(value)[2:]:
            text = text.replace(f"<{name}{suffix}>", form)
    for name, value in values.items():
        tag, raw = re.escape(f"<{name}>"), bech32_bytes(value)
        if raw:
            text = re.sub(rf"(?<=[0-9a-fA-F]){tag}|{tag}(?=[0-9a-fA-F])", raw.hex(), text)
        text = text.replace(f"<{name}>", value)
    return text


def recheck(args) -> dict:
    """Rewrite a dated record from its own transcript with the current checks and redaction. The party
    addresses come from the environment; the transcript must restore with them (the current redaction may
    hide more than the record's) and prepare the same transaction."""
    old, redacted = load(args.record / "record.json"), (args.record / "transcript.jsonl").read_text()
    parties = {n: os.environ[n] for n in (SENDER_ENV, RECEIVER_ENV) if os.environ.get(n)}
    if len(parties) != 2:
        raise ValueError(f"{SENDER_ENV} and {RECEIVER_ENV} must be the run's addresses")
    text = unredact(redacted, parties)
    again = redact(text, parties)
    if again != redact(redacted, parties) or unredact(again, parties) != text:
        raise ValueError("these addresses do not restore the transcript")
    source_checks = [c for c in old["checks"] if c["effect"].startswith(("mcp.json", "fluent/", "setup:"))]
    earlier = old.get("rechecked")
    original = (earlier.get("original") or {"result": earlier["previous"], "reason": earlier.get("previous_reason")}
                if earlier else {"result": old["result"], "reason": old.get("reason")})
    return write_record(args.record, old["date"], text.splitlines(), guide_info=old["guide"], reg=old["registration"],
                        probed=old["fluent"], source_checks=source_checks,
                        claude_version=old["agent"]["claude_code_version"], trp_key=old["trp_key"],
                        rechecked={"at": now(), "previous": old["result"], "previous_reason": old.get("reason"),
                                   "original": original},
                        same_tx=old["transaction"]["tx_hash"])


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
                           "error": call_failed(t["results"].get(c["id"]))} for c in t["calls"]],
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
        f"(`verify.py recheck`); it was {rechecked['previous']} before, and "
        f"{rechecked['original']['result']} when it ran.\n"))
    leaked = survivors(out, values)
    if leaked:
        for name in RECORD_FILES:
            (out / name).unlink(missing_ok=True)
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
    cmd = sub.add_parser("setup", help="write the setup session's settings; print the guide's check command")
    for flag in ("--guide-dir", "--work", "--guard-log", "--settings"):
        cmd.add_argument(flag, type=Path, required=True)
    cmd = sub.add_parser("guard", help="the setup session's PreToolUse hook (event on stdin; exit 2 refuses)")
    for flag in ("--work", "--log"):
        cmd.add_argument(flag, type=Path, required=True)
    cmd = sub.add_parser("sources", help="check the agent's configuration against the guide; JSON checks")
    cmd.add_argument("--guide-dir", type=Path, required=True)
    cmd.add_argument("--work", type=Path, required=True)
    cmd.add_argument("--setup-transcript", type=Path)
    cmd.add_argument("--guard-log", type=Path)
    cmd = sub.add_parser("probe", help="start the configured server once and list its tools")
    for flag in ("--work", "--log", "--out", "--home"):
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
    if args.command == "guard":  # any error refuses the command; the hook's `|| exit 2` covers a failed start
        try:
            return hook(args.work, args.log, json.load(sys.stdin))
        except Exception as err:
            print(f"refused by the journey's guard: {type(err).__name__}: {err}", file=sys.stderr)
            return 2
    try:
        return run(args)
    except (OSError, ValueError, KeyError, RuntimeError) as err:
        print(f"{type(err).__name__}: {err}", file=sys.stderr)
        return 1


def run(args) -> int:
    if args.command == "guide":
        info = guide(args.url, args.out)
        print(f"{len(info['pages'])} pages; tx3-lang/docs {info['docs']['tx3_lang_docs_sha'][:12]}")
    elif args.command == "setup":
        args.settings.write_text(dump(setup_settings(Path(__file__).resolve(), args.work, args.guard_log)))
        print(check_command(guide_text(args.guide_dir), args.work))
    elif args.command == "sources":
        checks = sources(args.guide_dir, args.work, fetch)
        if args.setup_transcript and args.guard_log:
            checks.append(guarded(args.setup_transcript, args.guard_log))
        print(dump(checks), end="")
        return 0 if all(c["passed"] for c in checks) else 1
    elif args.command == "probe":
        found, tool = probe(args.work, args.log, args.home), f"{registration(args.work)['slug']}_{OPERATION}"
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
