# Refreshing the onboarding inventory

The inventory lives in this public repository, under `inventory/`, on `main`. Evidence is
durable once its PR merges. A reviewer cites one inventory revision by its commit permalink,
`https://github.com/tx3-lang/e2e/blob/<commit>/inventory/README.md`. The records it links sit
at the same commit.

| Path | What it holds | Written by |
|---|---|---|
| `protocols.json` | The selected protocols, their operation, network and registry coordinate, the selection evidence (dated activity, TVL and wallet figures, or named data gaps) and the six client package references | hand, by review |
| `baseline.json` | The Catalyst Fund 14 and Milestone 1.1 entries, tracked separately and never counted as new | hand, by review |
| `evidence/<protocol>/<UTC stamp>-<kind>.json` | One dated record per release, check or run. Records are append-only: a newer record supersedes an older one, and both stay in the history. Two records of one kind with the same date are stored as `…-<kind>.json`, `…-<kind>-2.json`, …, and the higher number is the newer | `inventory.py record` / `ingest` |
| `evidence/<protocol>/cbor/<tx hash>.hex` | The unsigned transaction each resolution returned, named by its hash | `inventory.py ingest` |
| `expect/<protocol>/<version>/` | The release's public example: `inputs.json` (the arguments sent) and `expect.json` (the decoded effects it must produce) | the publication pass, by review |
| `rows/<protocol>.json`, `README.md` | The joined, machine-readable rows and the public Markdown | `inventory.py render`, never by hand |

Every command below runs from the repository root with only `python3` (3.9 or later).

## What makes a row complete

A row is complete when every item below exists for the **same release identity**: registry
scope/name/version, OCI manifest digest, TII digest, Git SHA, network and operation. Evidence
recorded for another identity (an older version, another network, other digests) does not count,
and the row names the mismatch. Evidence recorded while the release record left a field empty
still counts after a later record of that version fills the field, unless that version's records
conflict.

| Kind | Supplied by | Complete when |
|---|---|---|
| `release` | the protocol's publication pass | every identity field, the UTC release `date`, `source_tag`, `source_url`, the tagged `ci_run` and the `registry_url` page are present. Owner sign-off is not a completion condition: the row shows its status (requested, recorded or absent) and date whatever it is, and the approval receipt stays internal. Two records of one version that state different values for an identity field are a conflict, because a published version is never replaced. A later record that fills a field an earlier one left empty is a correction. A correction keeps the version's first release `date`: the row shows the date of the version's first release record, whatever date the correction carries |
| `reconciliation` | TxPipe, before counting | `coordinate` matches and `result` is `new`. Public identities and aliases (for example Dano Finance and Danogo) are checked against existing source, the historical catalog and every live registry namespace, and the record lists what was `checked`. A coordinate already in the baseline never counts |
| `resolution` | journey 13, via the refresh workflow | the pulled release matched both digests, the network's public TRP returned an unsigned transaction that a second identical request reproduced byte for byte (a differing pair is re-sent, up to three attempts, and the record keeps `attempts`), its independently decoded effects match `expect.json`, and its validity interval, when it has one, contains the slot it was resolved at |
| `registry` | journey 13 | the release README carries the version and the six client package references, and every recorded link of the release (registry page, source, CI run) answers. Whether the README also carries the docs, example, MCP tools and Skill links is shown as a note, not an outstanding item: the row itself links that evidence, each item verified on its own. When the pull or a digest check fails first, the row shows that reason |
| `clients` | the client checks' combined result (`client_check.py combine` in journey `13-client-checks`) | each of the six languages in `protocols.json` has a row with `language`, `runtime_package`, `runtime_version`, `tx3c_version`, `trix_version`, `run_url`, `date` and `result: pass`, and any identity field a row states is the release's |
| `docs` | `inventory.py docs`, from the `docs` page and example `protocols.json` names for the protocol | `docs_url` and the versioned `example_url` are recorded with `result: pass`, and both answered an HTTP readback (`links`). A page that is not live yet is recorded as outstanding with its status; the next readback records the pass |
| `tools` | the [tools-and-Skills inventory](tools-and-skills/README.md) row of the protocol, or a `tools` record of this inventory's own (which wins when present) | the tools-and-Skills row is complete for the same coordinate, version, manifest and TII digests, network and operation; the row links it by anchor. A `tools` record of its own needs `tools_url`, `skill_url` and the dated `verification_url`, `tool_operation` the release's operation, and `result: pass` |

A bundle record (every kind except `release` and `reconciliation`) is evidence for the release
its producer states, in an `identity` object or as top-level fields, as the client checks' result
does. A record that states no identity is keyed to the protocol's current release, so a later
producer only states what it verified. Fields a record leaves unstated are filled from the current
release only when the fields it does state agree with it. A record stating another release is kept
as stated, and the row reports that its latest evidence is for another release. A record may carry
a `reason`, the diagnosis shown when it is not `pass`.

`record` refuses what the join cannot read: a `date` that is not a UTC timestamp such as
`2026-11-20T12:00:00Z` (an offset is converted to UTC; a date without a time or zone is refused), an
`identity` that is not an object of text fields, a release without its identity's scope, name and
version, a `sign_off` or `links_checked` that is not an object, lists (`languages`, `checks`,
`links`) that are present but not lists of objects, a language row whose `language` is not text,
and links (`*_url`, `ci_run`, each language's `run_url`) that are not http(s) URLs. A malformed
record already in Git is listed in the history as `invalid` with the reason and left out of the
join, so it cannot break a render.

## When a protocol is published

The publication pass supplies the pinned coordinate and evidence URLs in one reviewed PR, then
starts the public verification.

1. Write the release record and store it:

   ```json
   {
     "date": "2026-11-28T15:04:00Z",
     "identity": {"scope": "open-tx3", "name": "minswap-v2", "version": "0.1.0",
                  "manifest_digest": "sha256:…", "tii_digest": "sha256:…", "git_sha": "…",
                  "network": "preprod", "operation": "place_exact_in_order"},
     "source_tag": "v0.1.0",
     "source_url": "https://github.com/…/tree/v0.1.0",
     "ci_run": "https://github.com/…/actions/runs/…",
     "registry_url": "https://tx3.land/protocol/open-tx3/minswap-v2",
     "sign_off": {"status": "recorded", "date": "2026-11-27"}
   }
   ```

   ```sh
   python3 inventory/lib/inventory.py record --protocol minswap-v2 --kind release release.json
   ```

2. Add `inventory/expect/minswap-v2/0.1.0/inputs.json` (the public example's arguments: funded
   public addresses and amounts, never keys) and `expect.json` (below). Take both from the live
   chain state at publication: the pool, market or config UTxOs the example spends and references
   must still be unspent when the first refresh runs, and `expect.json` pins those refs in `spends`
   and `references`, which is how "at the same market state" is checked. The mapping's checked-in
   comparison fixture shows which effects to expect, but its inputs are usually spent already,
   because pool and market UTxOs move with every batch or swap. If they move before the first
   refresh passes, update both files for that version in a reviewed PR and refresh again. An input
   that depends on when the example resolves, such as a validity window or a protocol's own epoch,
   is a clock input (see [Clock inputs](#clock-inputs)), never a fixed value: a fixed window
   expires minutes after review. Store the `reconciliation` record the same way.
3. Open a PR with only those files, and the `rows/` and `README.md` files `record` regenerated.
   Review and merge it.
4. Start the public verification:

   ```sh
   gh workflow run inventory-refresh.yml -R tx3-lang/e2e -f protocol=minswap-v2
   ```

   The workflow's `verify` job runs journey 13 on the stable toolchain with a read-only token. It
   pulls the release into an empty consumer, checks both digests, resolves the example twice on
   the network's public TRP, decodes and compares the result, and checks the README and its links,
   then uploads the dated records. The `publish` job, the only one that can write and which runs
   only this repository's code, stores the records and opens a generated evidence PR. Review and
   merge that PR. If GitHub Actions may not open PRs in this repository, the workflow still pushes
   its `inventory/<protocol>-<stamp>` branch, and a maintainer opens the PR from it.

## When docs, tools, Skills or clients release later

Only the affected row changes, and the release's passing resolution is kept. The refresh's default
`resolve=auto` resolves the example again only while the release's latest resolution is not a pass;
afterwards it pulls and verifies the release and rechecks only its registry entry and links. The
example's live inputs are spent by then, so resolving again would fail for reasons unrelated to the
new release. Pass `-f resolve=always` to resolve again on purpose, after updating the version's
`inputs.json` and `expect.json`. Its result becomes the latest resolution either way, so a failed
`always` run makes the next `auto` refresh resolve again too.

Merge the previous evidence PR of that protocol before refreshing it again. The refresh refuses to
start while an `inventory/<protocol>-<stamp>` branch holds records of that protocol that `main`
lacks, whether its PR is open or was never opened. Without those records the run would resolve
again and could supersede their pass. Merge that PR, or close it and delete its branch, and then
dispatch the refresh.

Name the docs page and its worked example in the protocol's `docs` entry in `protocols.json`
(`{"docs_url": "…", "example_url": "…"}`), then read them back. Either store the record locally
and open a PR, or dispatch the refresh, which reads them back before journey 13 and stores the
record with the rest:

```sh
python3 inventory/lib/inventory.py docs --protocol minswap-v2
gh workflow run inventory-refresh.yml -R tx3-lang/e2e -f protocol=minswap-v2
```

Tools come from the protocol's row in the [tools-and-Skills inventory](tools-and-skills/README.md)
(journey 14), joined at render time; nothing is copied. Client checks are recorded as emitted:

```sh
python3 inventory/lib/inventory.py record --protocol minswap-v2 --kind clients client-checks-result.json
```

The release README is a layer of the version's OCI manifest, fixed by the manifest digest, so a
published version's README keeps the links it shipped with. Whether it carries the docs, example,
tools and Skill links is shown as a note on the row, not an outstanding item; a later patch release
can add them.

The client checks' combined result is stored as it is emitted: its top-level identity, its overall
`result`, and one row per language with that language's `reason`. A failed, skipped or unavailable
language stays visible as an outstanding item.

## Retries and concurrent refreshes

- Storing a record identical to one already stored adds nothing, so a retried command is
  harmless. A rerun of the workflow adds a newly dated run, and the history keeps both.
- Refreshes of one protocol queue behind each other. While the previous one's evidence PR is
  unmerged, a refresh fails at its unmerged-evidence check (see above), and so does a rerun after
  a run that pushed its branch. Dispatch it again once that PR is merged, or closed with its
  branch deleted. Refreshes of different protocols run in parallel and write disjoint files under
  `evidence/<protocol>/` and `rows/<protocol>.json`.
  If two evidence PRs then conflict on the generated `README.md`, merge `main` into the later PR
  and run `python3 inventory/lib/inventory.py render`. The README is derived from the evidence, so
  the result is the same whichever merges first.
- Two PRs that change different rows can merge without a Git conflict and still leave a README
  that no longer matches the merged evidence. The count line names the complete protocols, so two
  PRs that each change the count conflict on it instead of merging into a wrong total. If a
  rendering that `render --check` rejects still reaches `main`, the `Inventory` workflow on `main`
  re-renders it and opens a correction PR from `inventory/render-<commit>`. Merge that PR.
- A PR opened by the workflow's token does not trigger the offline `Inventory` check. Run
  `python3 inventory/lib/inventory.py render --check` before merging, or push to the branch to run
  it.

## What is never stored

Credentials, including the TRP key header, never appear in a record. Neither does private owner
correspondence: a release carries only the sign-off status and date. CI environment dumps are
excluded too. `record` refuses credential-shaped fields at any depth of a record, and recorded
endpoints drop any query string or user information.

## Expected effects

`expect.json` names each effect the decoded transaction must show, in the operation's own words.
Datum paths walk the Plutus data in its detailed JSON form (`constructor`, `fields`, `int`,
`bytes`, `list`, `map`). For example:

```json
{
  "network": "preprod",
  "outputs": [{
    "effect": "order output",
    "address": "addr_test1z…",
    "lovelace_parts": {"offered": 10000000, "batcher fee": 2000000, "deposit": 2000000},
    "assets": {},
    "datum": [
      {"effect": "receiver", "path": "fields.1.fields.0.bytes", "equals": "…"},
      {"effect": "minimum received", "path": "fields.4.int", "equals": 4321000}
    ]
  }],
  "spends": [{"effect": "pool input", "ref": "<tx hash>#<index>"}],
  "references": [{"effect": "config reference", "ref": "<tx hash>#<index>"}],
  "mint": [{"effect": "receipt minted", "unit": "<policy id>.<asset name hex>", "amount": 1}],
  "signers": [{"effect": "owner signs", "key_hash": "<28-byte hex>"}]
}
```

An output matches on its address, then on exactly its `lovelace` (or the sum of its named
`lovelace_parts`), exactly its `assets` and each datum field. Every output address must belong to
`network`. Where the output also holds tokens the example does not fix (wallet change, a script
UTxO the resolver picks), state `assets_include` instead of `assets`: each listed unit must be held
in exactly that amount, and other units are ignored. State at least one of these value or datum
keys for every output, so the example says what the address receives.

Outputs the example does not state are checked only for their network. Where the operation fixes
every output (for example "the successor and the receipt only"), set `"exact_outputs": true` at the
top level: the check `outputs: only stated` then fails and names each output address that no stated
output names. Several outputs at one stated address, such as change beside a receipt, still pass.

A transaction with a validity interval must also contain the slot it was resolved at,
so an expired window never counts.

## Clock inputs

An `inputs.json` value can follow the clock. The journey fixes it just before it resolves the
example (`inventory.py at`), and the resolution record stores the values it sent. Journey 14 fixes
it the same way before it calls the operation's tool.

| Value | Fixed as |
|---|---|
| `{"$clock": "slot", "offset": -120}` | the network's slot `offset` seconds from now |
| `{"$clock": "period", "offset": -120, "boundary_ms": 1647899091000, "length_ms": 1800000, "first": 328}` | the count of fixed periods (a protocol's own epoch, say) at `offset` seconds from now: `first` plus the whole periods of `length_ms` since `boundary_ms` |

An `expect.json` value written `{"$input": "<name>"}` is that input's fixed value, so an effect
that records the epoch or slot is still checked exactly. For example, the Dano example's window is
two minutes before now to four minutes after, inside the pool's 360-slot limit, and its
`current_epoch` is the Danogo epoch at the window's start. `inventory.py inputs --protocol <id>`
prints the current release's inputs fixed now, as the client checks' `args` take them.

## Reproducing a row by hand

Take the TII layer of the release (its digest is in the row) and its `transactions.<operation>.tir`.
Merge the profile's `environment` and `parties` with the example's inputs into `args`. Take the
inputs from the resolution record, or fix clock inputs to now with
`python3 inventory/lib/inventory.py inputs --protocol <id>`. POST
`{"jsonrpc":"2.0","method":"trp.resolve","id":"1","params":{"tir":<tir>,"args":<args>}}` to the
network's public endpoint, `https://cardano-<network>.trp-m1.demeter.run`, with the public
`dmtr-api-key` that `trix` ships (`python3 inventory/lib/inventory.py endpoint --network <network>`
prints both). The answer's `tx` is the unsigned transaction. Decode it with
`python3 inventory/lib/cardano_tx.py < tx.hex`. Journey 13 performs exactly these steps;
`journeys/13-public-resolution/README.md` shows how to run it locally.
