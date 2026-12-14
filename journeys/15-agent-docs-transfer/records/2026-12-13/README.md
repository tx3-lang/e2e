# 2026-12-13: pass

Passed: every check in `record.json` holds.

Claude Code 2.1.346 (Claude Code) (claude-opus-5-5) set up Tx3 Fluent from <https://docs.txpipe.io/tx3/consuming/agents> alone, then a second fresh
session prepared one unsigned preprod Transfer and explained it. `record.json` holds the docs
revisions, the versions and digests, every tool call with its inputs, the transaction hash with
its decoded effects, and each check; `transcript.jsonl` is both sessions' stream-JSON.
Environment values appear as `<NAME>`, including the address bytes in the transcript's CBOR, and an
address's credential hashes as `<NAME:payment>` and `<NAME:stake>`. The transaction's input
reference still identifies the sender on-chain.
To rerun it, see `journeys/15-agent-docs-transfer/README.md`.

Re-checked on 2026-12-13 from this transcript with the verifier of that day (`verify.py recheck`); it was pass before, and outstanding when it ran.
