# 14-fluent-tools

One onboarded protocol, used the way an assistant uses it through Tx3 Fluent, from a clean
client. The journey fetches the reviewed registrations (`deploy/hosted/registrations`) at one
tx3-fluent Git ref, pulls a released Fluent image and writes a stdio configuration with one
`[[selections]]` entry: the protocol's registration on its network. It then starts
`fluent serve --stdio` in a fresh container and, over MCP:

1. calls `initialize` and checks the server is `tx3-fluent`;
2. calls `tools/list` and checks the operation's tool, `{slug}_{network}_{operation}`, is listed;
3. calls `fluent_get_skill` and checks the skill it returns is the pinned artifact's skill layer:
   the journey fetches the layer from the registry by the registration's manifest digest, checks
   both blobs by digest, and compares the served Markdown, without the `## Deployments` section
   Fluent writes, to the layer's body;
4. calls the operation's tool with `inventory/expect/<protocol>/<version>/inputs.json`, its clock
   inputs fixed at the run as journey 13 fixes them, decodes the unsigned CBOR with
   `inventory/lib/cardano_tx.py` and compares it with `expect.json`;
5. for `transfer` only, calls the tool again with an unfunded public address as sender and checks
   the answer is an `insufficient_funds` error that names the shortfall (an amount) and tells the
   user what to do (fund the address, or lower the amount). The exact message is recorded either way.

- **Scope:** live network, read-only. Fluent resolves on the network's public TRP with the
  public key trix ships; nothing is signed or submitted. The inputs are public addresses.
- **Input:** `FLUENT_TOOLS_IMAGE` (`ghcr.io/tx3-lang/tx3-fluent:<tag>`), `FLUENT_TOOLS_REF` (a
  tx3-fluent branch, tag or full commit; default `main`) and `FLUENT_TOOLS_PROTOCOL` (an id from
  `inventory/tools-and-skills/protocols.json`). Without an image the journey **skips green**, so it
  can sit in the auto-discovered suite. It needs `python3`, `git` and `docker`.
- **Output:** one dated record, `tools.json`, and the unsigned CBOR under `cbor/<tx hash>.hex`, in
  `FLUENT_TOOLS_OUT` (default `./evidence`). The record names the UTC date, the image and its
  digest, the registrations ref and commit, the tool, the protocol version and digests, the inputs,
  the transaction hash, the decoded effects, every check and the insufficient-funds answer. A
  protocol with no registration at the ref, or one pinning another version, and any failure on
  the way, still writes an `outstanding` record with the reason, and the journey fails.
- **Chain references:** the operation's arguments are the example's `inputs.json` as committed,
  with only its clock inputs fixed at the run. Pool, market and manager UTxOs in it move with use; update `inputs.json` and `expect.json` for
  that version in a reviewed PR before rerunning, as `inventory/REFRESH.md` describes.
- **Offline test:** `inventory/tests/test_fluent_tools.py` replays a recorded conversation with the
  iteration-2 Fluent (`inventory/tests/fixtures/fluent/`) case by case, and runs this journey
  through `run.sh` with a fake server and a loopback registry.

`.github/workflows/fluent-tools.yml` runs this journey per protocol (or for `all`) on the stable
toolchain and opens an evidence PR that stores the records under
`inventory/tools-and-skills/evidence/` and re-renders
[the tools-and-Skills inventory](../../inventory/tools-and-skills/README.md):

```sh
gh workflow run fluent-tools.yml -R tx3-lang/e2e -f protocol=all \
  -f image=ghcr.io/tx3-lang/tx3-fluent:<tag> -f ref=<tx3-fluent ref>
```

After rendering, the publish job checks every link the inventory shows: the registry,
registration, self-hosting and run links must answer a GET with their own page (a redirect to
another page, such as the registry's index for an unknown protocol, is a broken link), and each
journey record must exist beside the README. The hosted MCP endpoint is not checked, because it does not answer a plain GET.
The result goes in the run summary, and a broken link fails the run once the evidence PR is open.
To check by hand: `python3 inventory/lib/fluent_tools.py links`.

To run it by hand (any `trix` satisfies `run.sh`; this journey does not use it):

```sh
FLUENT_TOOLS_IMAGE=ghcr.io/tx3-lang/tx3-fluent:<tag> FLUENT_TOOLS_REF=main \
FLUENT_TOOLS_PROTOCOL=transfer FLUENT_TOOLS_OUT=/path/to/evidence \
  ./run.sh --journey 14-fluent-tools --verbose
python3 inventory/lib/fluent_tools.py ingest /path/to/evidence
```

A row of the inventory is complete when its latest record passed for the package, version, operation,
network and tool (`{slug}_{network}_{operation}`) listed, from a
dispatched run (the record carries the run URL), with the manifest, TII and skill layer digests,
the image digest, the registration path and the self-hosting guide at that ref. Two runs for
different protocols write disjoint evidence; if their PRs conflict on the generated `README.md`,
merge `main` into the later one and run `python3 inventory/lib/fluent_tools.py render`.
