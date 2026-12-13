# 15-agent-docs-transfer

A fresh AI agent, given only the public agent guide
(<https://docs.txpipe.io/tx3/consuming/agents>), sets up Tx3 Fluent and prepares one unsigned
preprod Transfer. The run is recorded so that an auditor can check what the agent did against the
decoded transaction.

1. **The guide.** `verify.py guide` fetches the guide and every page below it that its raw
   source links, keeps their raw Markdown, and reads the docs revisions through the public GitHub
   API: the `tx3-lang/docs` commit of the raw source, the head of `txpipe/docs` `main` (which the
   site deploys) and that commit's pin of `submodules/tx3`.
2. **Setup session.** A headless Claude Code session (`claude-opus-5-5`) gets the guide URL and
   [`prompts/setup.md`](prompts/setup.md): set up Fluent over stdio for preprod Transfer as the
   page says, with the Fluent directory and `mcp.json` in its working directory. It may fetch
   pages from the docs site and GitHub, write files in its working directory, and run only the
   guide's commands: `mkdir -p`, `cd`, `curl -fsSLO` of tx3-fluent files (also as
   `cd … && curl -fsSLO …`, or `curl -fsSL -o <path>` of the same files), `docker pull` of the
   tx3-fluent image, and the guide's configuration check exactly as the guide writes it, with
   `~/fluent` at the working directory's (`verify.py setup` reads it from the guide). A
   `PreToolUse` hook (`verify.py guard`, passed with `--settings`) sees every Bash command first
   and refuses a `curl` that writes outside the working directory, fetches anything but a
   tx3-fluent file (or a URL with `.` or `..` segments), uses another option, chains anything
   but `cd` and `curl` with `&&`, or holds any character but letters, digits, spaces and
   `_ . / : @ + , - &`, so that no quote, substitution, glob, comment, `~` or zsh `=name` makes
   the shell run something other than what the guard read. The hook runs with the harness's own
   Python interpreter, not one found on the session's `PATH`, and any failure, including one to
   start, exits 2, which refuses the command. The preprod TRP key is named, never given.
3. **Sources.** `verify.py sources` fails the run if `mcp.json` or `fluent/fluent.toml` names a
   URL that the guide's raw text does not contain; if `mcp.json` does not run the guide's
   command line (the guide's `mcpServers` example, mounting the working directory's `fluent`
   folder), names an image the guide does not give whole and with its version, or reads a
   variable the guide's `env` does not name; if a file the guide downloads with `curl -fsSLO`
   differs from what that URL serves now, or cannot be fetched; or if a Bash call of the setup
   session did not go past the guard (a command run twice must be logged twice). `verify.py probe`
   then starts the server as
   `mcp.json` says, once, with only the environment the use session's client gives it (`PATH`,
   `DOCKER_HOST`, `TRP_PREPROD_API_KEY` and the throwaway `HOME`), and checks that it offers the
   registration's Transfer tool.
4. **Use session.** A second fresh session runs with `--strict-mcp-config`, that `mcp.json` and no
   built-in tools. The user asks it to send 2 ADA on preprod from `TEST_PARTY_A_ADDRESS` to a
   friend, without the friend's address ([`prompts/request.md`](prompts/request.md)). In a
   resumed turn the harness gives `TEST_PARTY_B_ADDRESS` as the receiver
   ([`prompts/answer.md`](prompts/answer.md)), says once more to go ahead if no transaction was
   prepared ([`prompts/confirm.md`](prompts/confirm.md)), and then asks for an explanation before
   signing ([`prompts/explain.md`](prompts/explain.md)).
5. **Verifier.** `verify.py verify` reads the stream-JSON transcript and checks that the agent
   loaded the Skill (`fluent_get_skill`) before the transaction tool; called the registration's
   Transfer tool (`transfer_preprod_transfer`) and Fluent reports preprod; prepared nothing
   before it had the receiver, asked for it, and used no address the user did not give; and sent
   `quantity` 2000000. It decodes the returned CBOR with the inventory's independent decoder
   (`inventory/lib/cardano_tx.py`) and checks the hash, the payment of exactly 2 ADA to the
   receiver, that every other output returns to the sender, that nothing is minted, and that the
   fee and outputs match Fluent's summary. The explanation must name preprod, the amount and the
   fee, say that nothing is signed, and state no exact amount or address that the transaction does
   not hold. An amount must match to the precision it is written to (half a step either way). An
   amount written next to "fee" on its own line, in the cell after "fee" in a table row,
   opening the line after a bare "Fee" heading or label (`## Fee`, `**Fee:**`), or behind an
   `Amount:`, `Value:` or `Cost:` label in the list under such a heading, must be the fee; one
   called change the same ways must be an output other than the payment. The list under a heading
   ends at a labelled item, a paragraph or another heading. A role word labels a total, not the
   fee, after "including", "incl.", "plus" or "+" (or "with" after "total") with no amount right
   before those, and with only a label separator before the amount ("Total incl. fee: …"); "a fee
   of" is always the fee. An operand of `+`, `−` or `-` with an amount on the operator's other
   side may be any amount the transaction holds. An amount after `=` with amounts joined by those
   operators before it in its clause, words allowed around them, is their sum: it takes the role
   that labels the first operand, or, at the start of a line, the heading's; otherwise any amount
   the transaction holds. `X ADA = N lovelace` is one amount written twice and keeps its role;
   an amount after `=` in the same unit does not. An amount hedged as approximate ("about 0.17
   ADA", "1.49 ADA or so") is a comparison, such as a warning that the fee is high, and is not
   held to the transaction.

   The agent asks for the receiver with a question or a request such as "Please send me …", in
   a sentence that names the receiver, recipient, receiving or destination address, or that asks
   for an address to send to: "which", "what", "whose", "target", "payee", "their", a possessive
   ("your friend's") or a request ("send me the", "I need a") up to three words before it, or
   "of your friend", "for the recipient", "… to send … to" or "should receive" after it.
   "Your address", "my preprod address", "your wallet's address", "the sender address" and an
   address sent from are the sender's; "your friend's address" is not. A line that ends in a
   colon reads together with the line after it, or with each item of the list after it ("I need:"
   and a list). A label and its value ("Recipient: your friend") states the value: only the
   value, or a label that names an address and is not followed by one, reads with the line before.

The guide documents `open-tx3/transfer:0.1.1`, whose Transfer takes `sender`, `receiver` and
`quantity`, so the input the request leaves out is the receiver.

## Record

Each run writes `records/<UTC date>/` (or `AGENT_DOCS_OUT`):

- `record.json`: the date, the guide pages with their raw sources, the docs revisions, the
  Claude Code version and model, the Fluent server version, image and digest, the registration
  (registry, reference, manifest and TII digests), the prompts, every tool call with its inputs,
  the transaction hash, the SHA-256 of the unsigned CBOR, its decoded effects, the explanation,
  every check and the verdict (`pass` or `outstanding` with the reason).
- `transcript.jsonl`: both sessions' stream-JSON.
- `README.md`: the verdict and how to rerun it.

Every environment value the harness holds (both addresses, the TRP key and the model
credential) is replaced by `<NAME>`. An address's bytes are replaced too, wherever the CBOR in the
transcript carries them, and its payment and stake credential hashes, which an address
inspection reports, become `<NAME:payment>` and `<NAME:stake>`. If any value survives in the
record's three files, the run fails and those files are removed; nothing else in the folder is
touched. The transaction's input reference is not redacted, so it still identifies the sender
on-chain.

A guide or registry fetch that fails, a configuration that names a source the guide does not
give, a server that does not offer the tool, a session that fails, or any check that does not hold
writes an `outstanding` record with the reason and fails the journey.

## Running it

It runs on a developer machine, never in CI: it spends model tokens and needs a funded address.
Without `AGENT_DOCS_JOURNEY=1`, or without the `claude` CLI, it skips green, so `run.sh` and CI
are unaffected. It needs Docker and `python3`, and these values, which the harness takes from the
environment by name:

| Variable | What it is |
| --- | --- |
| `TEST_PARTY_A_ADDRESS` | A preprod address holding more than 2 ADA plus the fee. Nothing is signed or submitted. |
| `TEST_PARTY_B_ADDRESS` | A preprod address to receive the 2 ADA. |
| `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` | The model credential. The agent runs under a throwaway `HOME`, which holds no Claude Code login; `claude setup-token` prints a token. |
| `TRP_API_KEY_PREPROD` | Optional. The preprod TRP key, passed to Fluent as `TRP_PREPROD_API_KEY`, the variable the guide names. Without it, the public preprod key that `trix` ships. |

`AGENT_DOCS_GUIDE_URL` points at another guide URL, `AGENT_DOCS_OUT` at another record folder (an
absolute path: `run.sh` runs the journey in a temporary folder that it deletes on a pass) and
`AGENT_DOCS_BUDGET_USD` caps each session's estimated spend (default 5).

From the repository root (any `trix` satisfies `run.sh`; this journey does not use it):

```sh
AGENT_DOCS_JOURNEY=1 TEST_PARTY_A_ADDRESS=<funded preprod sender> TEST_PARTY_B_ADDRESS=<preprod receiver> \
CLAUDE_CODE_OAUTH_TOKEN=<token> ./run.sh --journey 15-agent-docs-transfer --verbose
```

Commit the new `records/<UTC date>/` folder.

When a check turns out to be wrong, rather than the agent, fix it with a test and re-check the
committed record from its own transcript instead of spending another run. Pass the run's two
addresses: the transcript must restore with them and prepare the same transaction. The re-check
also applies the current redaction, and the record notes the verdict it replaced and the one the
run had.

```sh
TEST_PARTY_A_ADDRESS=<the run's sender> TEST_PARTY_B_ADDRESS=<the run's receiver> \
python3 journeys/15-agent-docs-transfer/verify.py recheck journeys/15-agent-docs-transfer/records/<UTC date>
```

## Offline tests

`tests/test_verify.py` runs the verifier against fixture transcripts built around a real preprod
Transfer that Fluent prepared: a passing run, the Skill not loaded, the wrong network, an invented
receiver, a transaction prepared before the agent had the receiver, a Skill loaded after it or
failing, no question asked (and a polite request that asks), an explanation that contradicts the
decoded outputs or swaps the fee and the change (and a hedged fee comparison that does not), a
transaction or Fluent report that differs from the expected effects, a registry fetch error, the
redaction (addresses, credential hashes, tokens and keys), the error flag of each tool call, the
re-check, the source and command checks, the probe's environment, the setup guard and the hook
as the settings write it. `.github/workflows/agent-docs-journey.yml` runs them, and checks that
the journey skips green without `AGENT_DOCS_JOURNEY` and refuses a relative `AGENT_DOCS_OUT`
before it creates anything:

```sh
python3 -m unittest discover -s journeys/15-agent-docs-transfer/tests -v
```
