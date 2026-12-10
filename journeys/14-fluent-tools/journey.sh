#!/usr/bin/env bash
#
# Journey 14 — Fluent tools from a clean client. See README.md for what this covers.
# Run via e2e/run.sh, which provides an isolated working directory.

source "${E2E_LIB:?E2E_LIB not set — run this journey via e2e/run.sh}"

JOURNEY_HOME="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TOOLS="${JOURNEY_HOME}/../../inventory/lib/fluent_tools.py"
FLUENT_REPO="https://github.com/tx3-lang/tx3-fluent.git"

journey_begin "14-fluent-tools" "serve one protocol from a released Fluent, list its tools, read its skill, prepare its operation"

# The fluent-tools workflow supplies the image; without it there is nothing
# to check, so the journey skips green in the offline suite.
IMAGE="${FLUENT_TOOLS_IMAGE:-}"
if [[ -z "${IMAGE}" ]]; then
  skip "FLUENT_TOOLS_IMAGE not set — skipping (journeys/14-fluent-tools/README.md supplies it)"
  journey_end
  exit 0
fi
PROTOCOL="${FLUENT_TOOLS_PROTOCOL:?FLUENT_TOOLS_PROTOCOL names the inventory row to check}"
REF="${FLUENT_TOOLS_REF:-main}"
OUT="${FLUENT_TOOLS_OUT:-${PWD}/evidence}"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
mkdir -p "${OUT}" data
rm -f "${OUT}/tools.json"

# journey <extra args…> — the Python side writes the record, whatever happens.
journey() {
  python3 "${TOOLS}" journey --protocol "${PROTOCOL}" --image "${IMAGE}" --ref "${REF}" --out "${OUT}" \
    --data "${PWD}/data" --registrations "${REGISTRATIONS:-${PWD}/none}" --commit "${COMMIT:-}" \
    --image-digest "${DIGEST:-}" --run-url "${FLUENT_TOOLS_RUN_URL:-}" --transcript "${PWD}/transcript.json" "$@"
}
outstanding() { journey --error "$1" >/dev/null; die "$1"; }
last_line() { grep -v '^[[:space:]]*$' "$1" | tail -n1; }

# 1. The reviewed registrations at the ref, from a fresh clone.
if [[ -n "${FLUENT_TOOLS_REGISTRATIONS:-}" ]]; then
  REGISTRATIONS="${FLUENT_TOOLS_REGISTRATIONS}"; COMMIT="${FLUENT_TOOLS_COMMIT:-}"
else
  info "→ fetch ${REF} of ${FLUENT_REPO}"
  if ! { git init -q src && git -C src fetch -q --depth 1 "${FLUENT_REPO}" "${REF}" \
         && git -C src checkout -q FETCH_HEAD; } > "${LAST_OUTPUT_FILE}" 2>&1; then
    outstanding "fetching tx3-fluent ${REF} failed: $(last_line "${LAST_OUTPUT_FILE}")"
  fi
  REGISTRATIONS="${PWD}/src/deploy/hosted/registrations"; COMMIT="$(git -C src rev-parse HEAD)"
fi
[[ -d "${REGISTRATIONS}" ]] || outstanding "tx3-fluent ${REF} has no deploy/hosted/registrations"
ok "registrations at ${REF}${COMMIT:+ (${COMMIT})}"

# 2. The released image, pulled fresh, and the stdio server it runs.
if [[ -n "${FLUENT_TOOLS_SERVER:-}" ]]; then
  read -r -a SERVER <<< "${FLUENT_TOOLS_SERVER}"; DIGEST="${FLUENT_TOOLS_IMAGE_DIGEST:-}"
else
  command -v docker >/dev/null 2>&1 || outstanding "docker is required to run ${IMAGE}"
  info "→ docker pull ${IMAGE}"
  docker pull -q "${IMAGE}" > "${LAST_OUTPUT_FILE}" 2>&1 \
    || outstanding "pulling ${IMAGE} failed: $(last_line "${LAST_OUTPUT_FILE}")"
  DIGEST="$(docker image inspect --format '{{index .RepoDigests 0}}' "${IMAGE}")"
  SERVER=(docker run -i --rm --user "$(id -u):$(id -g)" -e TRP_API_KEY -v "${PWD}/data:/data"
          "${IMAGE}" fluent serve --stdio --config /data/fluent.toml)
fi
ok "Fluent ${DIGEST:-${IMAGE}}"

# 3. One selection, the MCP conversation and the record.
info "→ serve ${PROTOCOL} over stdio and prepare its operation"
journey -- "${SERVER[@]}" > "${LAST_OUTPUT_FILE}" 2>&1
status=$?
if [[ "${status}" -ne 0 ]]; then
  err "$(cat "${LAST_OUTPUT_FILE}")"
  [[ -f data/fluent.log ]] && { printf -- '---- Fluent log ----\n' >&2; tail -n 20 data/fluent.log >&2; }
  die "${PROTOCOL} stays outstanding; ${OUT}/tools.json says why"
fi
ok "$(cat "${LAST_OUTPUT_FILE}")"
info "record written to ${OUT}/tools.json"
journey_end
