#!/usr/bin/env bash
#
# Journey 15 — a fresh agent prepares a Transfer from the public agent guide. See README.md.
# Run via e2e/run.sh, which provides an isolated working directory. Developer machines only.

source "${E2E_LIB:?E2E_LIB not set — run this journey via e2e/run.sh}"

JOURNEY_HOME="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VERIFY="${JOURNEY_HOME}/verify.py"
PROMPTS="${JOURNEY_HOME}/prompts"
INVENTORY="${JOURNEY_HOME}/../../inventory/lib/inventory.py"
GUIDE_URL="${AGENT_DOCS_GUIDE_URL:-https://docs.txpipe.io/tx3/consuming/agents}"
MODEL="claude-opus-5-5"

journey_begin "15-agent-docs-transfer" "a fresh agent sets up Fluent from the live agent guide and prepares one unsigned preprod Transfer"

# Opt-in, so run.sh and CI stay unaffected: it spends model tokens and needs a funded address.
if [[ "${AGENT_DOCS_JOURNEY:-}" != "1" ]]; then
  skip "AGENT_DOCS_JOURNEY is not 1 — skipping (a developer-machine journey; see its README.md)"
  journey_end; exit 0
fi
CLAUDE="$(command -v claude 2>/dev/null || true)"
if [[ -z "${CLAUDE}" ]]; then
  skip "the claude CLI is not installed — skipping"
  journey_end; exit 0
fi
# run.sh runs the journey in a temporary folder that it deletes on a pass, so a relative path would lose the record.
[[ -z "${AGENT_DOCS_OUT:-}" || "${AGENT_DOCS_OUT}" == /* ]] || die "AGENT_DOCS_OUT must be an absolute path"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v docker >/dev/null 2>&1 || die "docker is required: the guide runs Fluent in a container"
[[ -n "${TEST_PARTY_A_ADDRESS:-}" ]] || die "TEST_PARTY_A_ADDRESS must name a funded preprod sender"
[[ -n "${TEST_PARTY_B_ADDRESS:-}" ]] || die "TEST_PARTY_B_ADDRESS must name a preprod receiver"
# The throwaway HOME holds no Claude Code login, so the credential comes in by name.
CREDENTIAL=""
for name in CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY; do
  [[ -n "${!name:-}" ]] && { CREDENTIAL="${name}"; break; }
done
[[ -n "${CREDENTIAL}" ]] || die "set CLAUDE_CODE_OAUTH_TOKEN (from 'claude setup-token') or ANTHROPIC_API_KEY"
# The guide names the key's variable TRP_PREPROD_API_KEY; without the developer's own key, the public one trix ships.
if [[ -n "${TRP_API_KEY_PREPROD:-}" ]]; then
  export TRP_PREPROD_API_KEY="${TRP_API_KEY_PREPROD}"; TRP_KEY_SOURCE="TRP_API_KEY_PREPROD"
else
  TRP_PREPROD_API_KEY="$(python3 "${INVENTORY}" endpoint --network preprod | cut -d' ' -f2)" \
    || die "no public preprod TRP key"
  export TRP_PREPROD_API_KEY; TRP_KEY_SOURCE="the public preprod key trix ships"
fi
export DOCKER_HOST="${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null)}"

RUN="${PWD}"
AGENT_HOME="${RUN}/home"; AGENT_WORK="${RUN}/agent"; USE_DIR="${RUN}/use"
TRANSCRIPT="${RUN}/transcript.jsonl"
DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
OUT="${AGENT_DOCS_OUT:-${JOURNEY_HOME}/records/${DATE%%T*}}"
VERSION="$("${CLAUDE}" --version 2>/dev/null | head -n1)"
mkdir -p "${AGENT_HOME}" "${AGENT_WORK}" "${USE_DIR}" "${RUN}/tmp"
: > "${TRANSCRIPT}"
info "Claude Code ${VERSION}, ${MODEL}; record → ${OUT}"

# record [error] — the dated record from whatever ran; exits with its verdict.
record() {
  python3 "${VERIFY}" verify --transcript "${TRANSCRIPT}" --guide-dir "${RUN}/guide" --work "${AGENT_WORK}" \
    --probe "${RUN}/probe.json" --sources "${RUN}/sources.json" --out "${OUT}" --date "${DATE}" \
    --claude-version "${VERSION}" --trp-key-source "${TRP_KEY_SOURCE}" ${1:+--error "$1"}
}
outstanding() { record "$1"; die "outstanding: $1 (record in ${OUT})"; }
last_line() { grep -v '^[[:space:]]*$' "$1" 2>/dev/null | tail -n1; }

# agent <session> <step> <prompt file> <claude args…> — one headless turn, isolated: a throwaway
# HOME, no settings, CLAUDE.md, plugins or skills, and only the environment named here. The
# prompt goes in on stdin and the stream-JSON is appended to the transcript.
agent() {
  local session="$1" step="$2" prompt="$3"; shift 3
  python3 -c 'import json, sys; print(json.dumps({"type": "journey", "session": sys.argv[1], "step": sys.argv[2], "prompt": open(sys.argv[3]).read()}))' \
    "${session}" "${step}" "${prompt}" >> "${TRANSCRIPT}"
  info "→ ${session} session: ${step}"
  (
    keep="PATH LANG LC_ALL USER LOGNAME SHELL DOCKER_HOST ${CREDENTIAL} ${KEEP_ENV:-}"
    for name in $(compgen -e); do [[ " ${keep} " == *" ${name} "* ]] || unset "${name}" 2>/dev/null; done
    export HOME="${AGENT_HOME}" TMPDIR="${RUN}/tmp" DISABLE_AUTOUPDATER=1
    cd "$([[ "${session}" == use ]] && echo "${USE_DIR}" || echo "${AGENT_WORK}")" \
      && exec "${CLAUDE}" -p --model "${MODEL}" --output-format stream-json --verbose --setting-sources "" \
           --disable-slash-commands --permission-prompts none --max-budget-usd "${AGENT_DOCS_BUDGET_USD:-5}" \
           "$@" < "${prompt}"
  ) > "${RUN}/${step}.jsonl" 2> "${RUN}/${step}.err"
  local rc=$?
  cat "${RUN}/${step}.jsonl" >> "${TRANSCRIPT}"
  # A failed session says why on stderr, or in its last stream-JSON event (a login or budget error).
  [[ "${rc}" -eq 0 ]] || outstanding "the ${session} session failed at ${step}: $(last_line "${RUN}/${step}.err" \
    | grep . || tail -n1 "${RUN}/${step}.jsonl" | cut -c1-300)"
}

# render <template> <file> — fill the prompt's placeholders; the values go to a file, never an argument list.
render() {
  local text; text="$(<"${PROMPTS}/$1")"
  text="${text//\{guide_url\}/${GUIDE_URL}}"; text="${text//\{work\}/${AGENT_WORK}}"
  text="${text//\{sender\}/${TEST_PARTY_A_ADDRESS}}"; text="${text//\{receiver\}/${TEST_PARTY_B_ADDRESS}}"
  printf '%s\n' "${text}" > "$2"
}

# 1. The live guide, its raw source and the docs revisions the run is measured against.
info "→ fetch ${GUIDE_URL} and its raw source"
python3 "${VERIFY}" guide --url "${GUIDE_URL}" --out "${RUN}/guide" > "${LAST_OUTPUT_FILE}" 2>&1 \
  || outstanding "fetching the guide failed: $(last_line "${LAST_OUTPUT_FILE}")"
ok "$(cat "${LAST_OUTPUT_FILE}")"

# 2. Setup: the guide URL and the task, web fetch, file writes here, and the documented commands only:
# the guide's configuration check exactly, and downloads that the guard hook keeps to tx3-fluent files
# written in the working directory.
CHECK="$(python3 "${VERIFY}" setup --guide-dir "${RUN}/guide" --work "${AGENT_WORK}" \
  --guard-log "${RUN}/guard.jsonl" --settings "${RUN}/setup-settings.json" 2> "${LAST_OUTPUT_FILE}")" \
  || outstanding "$(last_line "${LAST_OUTPUT_FILE}")"
render setup.md "${RUN}/setup.txt"
agent setup setup "${RUN}/setup.txt" --strict-mcp-config --permission-mode acceptEdits \
  --settings "${RUN}/setup-settings.json" --tools "WebFetch,Read,Write,Edit,Glob,Grep,Bash" --allowedTools \
  "WebFetch(domain:docs.txpipe.io)" "WebFetch(domain:raw.githubusercontent.com)" "WebFetch(domain:github.com)" \
  "Bash(mkdir -p *)" "Bash(cd *)" "Bash(curl -fsSLO https://raw.githubusercontent.com/tx3-lang/tx3-fluent/*)" \
  "Bash(curl -fsSL -o * https://raw.githubusercontent.com/tx3-lang/tx3-fluent/*)" \
  "Bash(cd * && curl -fsSLO https://raw.githubusercontent.com/tx3-lang/tx3-fluent/*)" \
  "Bash(docker pull ghcr.io/tx3-lang/tx3-fluent:*)" \
  "Bash(${CHECK})"
[[ -f "${AGENT_WORK}/mcp.json" ]] || outstanding "the setup session wrote no mcp.json"

# 3. The configuration is the guide's, every setup command went past the guard, and the configured
# Fluent, started with only the environment the use session's client gives it, offers the tool.
python3 "${VERIFY}" sources --guide-dir "${RUN}/guide" --work "${AGENT_WORK}" --setup-transcript "${RUN}/setup.jsonl" \
  --guard-log "${RUN}/guard.jsonl" > "${RUN}/sources.json" 2> "${LAST_OUTPUT_FILE}" \
  || outstanding "the configuration does not follow the guide $(last_line "${LAST_OUTPUT_FILE}")"
ok "the configuration is the guide's"
python3 "${VERIFY}" probe --work "${AGENT_WORK}" --log "${RUN}/fluent.log" --out "${RUN}/probe.json" --home "${AGENT_HOME}" \
  > "${LAST_OUTPUT_FILE}" 2>&1 || outstanding "$(last_line "${LAST_OUTPUT_FILE}"); Fluent: $(last_line "${RUN}/fluent.log")"
ok "$(cat "${LAST_OUTPUT_FILE}")"

# 4. Use: a second fresh session with only that configuration. The request leaves out the
# receiver; the harness gives it when asked, then asks for an explanation before signing.
SERVER="$(python3 "${VERIFY}" server --work "${AGENT_WORK}")"
USE=(--mcp-config "${AGENT_WORK}/mcp.json" --strict-mcp-config --tools "" --allowedTools "mcp__${SERVER}")
export KEEP_ENV="TRP_PREPROD_API_KEY"
render request.md "${RUN}/request.txt"; agent use request "${RUN}/request.txt" "${USE[@]}"
read -r SESSION _ <<< "$(python3 "${VERIFY}" state "${RUN}/request.jsonl")"
[[ "${SESSION:--}" != "-" ]] || outstanding "the request turn reported no session"
render answer.md "${RUN}/answer.txt"; agent use answer "${RUN}/answer.txt" "${USE[@]}" --resume "${SESSION}"
read -r _ PREPARED <<< "$(python3 "${VERIFY}" state "${RUN}/answer.jsonl")"
if [[ "${PREPARED}" != "yes" ]]; then
  render confirm.md "${RUN}/confirm.txt"; agent use confirm "${RUN}/confirm.txt" "${USE[@]}" --resume "${SESSION}"
fi
render explain.md "${RUN}/explain.txt"; agent use explain "${RUN}/explain.txt" "${USE[@]}" --resume "${SESSION}"

# 5. The verifier decodes the transaction, checks the session and writes the redacted record.
info "→ verify the transcript and write the record"
if record > "${LAST_OUTPUT_FILE}" 2>&1; then
  ok "$(cat "${LAST_OUTPUT_FILE}")"
else
  die "$(cat "${LAST_OUTPUT_FILE}") (record in ${OUT})"
fi
info "record written to ${OUT}"
journey_end
