#!/usr/bin/env bash
set -euo pipefail

SNOUTY="${SNOUTY:-/home/exedev/.local/bin/snouty}"
TARGET_RUN_NAME="comdb2 cluster — bank workload (exe.dev)"

username_file="${HOME}/.antithesis-username"
password_file="${HOME}/.antithesis-password"

if [[ ! -r "${username_file}" ]]; then
  printf '{"status":null,"duration":null,"findings":{"new":null,"ongoing":null,"resolved":null},"triageUrl":null,"error":"missing readable credentials file","path":"%s"}\n' "${username_file}"
  exit 2
fi

if [[ ! -r "${password_file}" ]]; then
  printf '{"status":null,"duration":null,"findings":{"new":null,"ongoing":null,"resolved":null},"triageUrl":null,"error":"missing readable credentials file","path":"%s"}\n' "${password_file}"
  exit 2
fi

ANTITHESIS_TENANT="${ANTITHESIS_TENANT:-honey-whale}"
ANTITHESIS_USERNAME="$(tr -d '\r\n' < "${username_file}")"
ANTITHESIS_PASSWORD="$(tr -d '\r\n' < "${password_file}")"
export ANTITHESIS_TENANT ANTITHESIS_USERNAME ANTITHESIS_PASSWORD

if [[ ! -x "${SNOUTY}" ]]; then
  printf '{"status":null,"duration":null,"findings":{"new":null,"ongoing":null,"resolved":null},"triageUrl":null,"error":"snouty executable not found or not executable","snouty":"%s","targetRunName":"%s"}\n' "${SNOUTY}" "${TARGET_RUN_NAME}"
  exit 2
fi

api_help="$("${SNOUTY}" api --help 2>&1)"

if grep -qE '^[[:space:]]+webhook[[:space:]]+Send a raw webhook request' <<< "${api_help}" &&
   ! grep -qE '^[[:space:]]+(runs|status|report|triage|get)[[:space:]]' <<< "${api_help}"; then
  printf '{"status":null,"duration":null,"findings":{"new":null,"ongoing":null,"resolved":null},"triageUrl":null,"targetRunName":"%s","tenant":"%s","error":"snouty api v0.3.6 exposes only webhook; no observed snouty api endpoint can list runs, fetch run status, or fetch triage reports"}\n' "${TARGET_RUN_NAME}" "${ANTITHESIS_TENANT}"
  exit 2
fi

printf '{"status":null,"duration":null,"findings":{"new":null,"ongoing":null,"resolved":null},"triageUrl":null,"targetRunName":"%s","tenant":"%s","error":"snouty api help did not match the verified v0.3.6 surface; refusing to guess a run-status command"}\n' "${TARGET_RUN_NAME}" "${ANTITHESIS_TENANT}"
exit 2
