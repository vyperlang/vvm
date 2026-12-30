#!/usr/bin/env bash
# Prepare a disposable Nexus 3 raw repository for the vvm mirror integration test.
set -euo pipefail

NEXUS_URL="${NEXUS_URL:-http://localhost:8081}"
REPO_NAME="${REPO_NAME:-vyper}"
CONTAINER_ID="${NEXUS_CONTAINER_ID:?NEXUS_CONTAINER_ID is required}"
NEW_PASSWORD="vvm-nexus3-admin"

echo "Waiting for Nexus at ${NEXUS_URL}"
for _ in $(seq 1 90); do
  if curl -sf "${NEXUS_URL}/service/rest/v1/status" >/dev/null; then
    break
  fi
  sleep 5
done
curl -sf "${NEXUS_URL}/service/rest/v1/status" >/dev/null

PASSWORD=""
for _ in $(seq 1 30); do
  if PASSWORD="$(docker exec "${CONTAINER_ID}" cat /nexus-data/admin.password 2>/dev/null)"; then
    if [ -n "${PASSWORD}" ]; then
      break
    fi
  fi
  sleep 2
done

AUTH=""
if [ -n "${PASSWORD}" ] && curl -sf -u "admin:${PASSWORD}" \
  "${NEXUS_URL}/service/rest/v1/security/users?userId=admin" >/dev/null; then
  AUTH="admin:${PASSWORD}"
  # Newer Nexus builds require the initial admin password to be changed.
  if curl -sf -u "${AUTH}" -X PUT "${NEXUS_URL}/service/rest/v1/security/users/admin/change-password" \
    -H "Content-Type: text/plain" \
    --data "${NEW_PASSWORD}"; then
    AUTH="admin:${NEW_PASSWORD}"
  fi
elif curl -sf -u "admin:${NEW_PASSWORD}" \
  "${NEXUS_URL}/service/rest/v1/security/users?userId=admin" >/dev/null; then
  AUTH="admin:${NEW_PASSWORD}"
else
  echo "Could not authenticate to Nexus as admin" >&2
  exit 1
fi

# Community Edition refuses writes until the EULA is accepted.
DISCLAIMER="$(curl -sf -u "${AUTH}" "${NEXUS_URL}/service/rest/v1/system/eula" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["disclaimer"])')"
python3 - "${DISCLAIMER}" <<'PY' > /tmp/nexus-eula.json
import json, sys
json.dump({"accepted": True, "disclaimer": sys.argv[1]}, sys.stdout)
PY
curl -sf -u "${AUTH}" -X POST "${NEXUS_URL}/service/rest/v1/system/eula" \
  -H "Content-Type: application/json" \
  --data @/tmp/nexus-eula.json

curl -sf -u "${AUTH}" -X PUT "${NEXUS_URL}/service/rest/v1/security/anonymous" \
  -H "Content-Type: application/json" \
  --data '{"enabled":true,"userId":"anonymous","realmName":"NexusAuthorizingRealm"}'

if ! curl -sf -u "${AUTH}" "${NEXUS_URL}/service/rest/v1/repositories/${REPO_NAME}" >/dev/null; then
  curl -sf -u "${AUTH}" -X POST "${NEXUS_URL}/service/rest/v1/repositories/raw/hosted" \
    -H "Content-Type: application/json" \
    --data "{
      \"name\": \"${REPO_NAME}\",
      \"online\": true,
      \"storage\": {
        \"blobStoreName\": \"default\",
        \"strictContentTypeValidation\": false,
        \"writePolicy\": \"ALLOW\"
      }
    }"
fi

upload() {
  local path="$1"
  local body="$2"
  printf '%s' "${body}" | curl -sf -u "${AUTH}" --upload-file - \
    "${NEXUS_URL}/repository/${REPO_NAME}/${path}"
}

upload "v0.4.0/vyper.0.4.0+commit.e9db8d9f.linux" "vyper-stub-0.4.0"
upload "v0.4.0/vyper.0.4.0+commit.e9db8d9f.darwin" "vyper-stub-0.4.0"
upload "v0.4.0/vyper.0.4.0+commit.e9db8d9f.windows.exe" "vyper-stub-0.4.0"
upload "v0.3.10/vyper.0.3.10+commit.91361694.linux" "vyper-stub-0.3.10"
upload "v0.3.10/vyper.0.3.10+commit.91361694.darwin" "vyper-stub-0.3.10"
upload "v0.3.10/vyper.0.3.10+commit.91361694.windows.exe" "vyper-stub-0.3.10"

echo "Waiting for Nexus browse index"
for _ in $(seq 1 30); do
  BASE_HTML="$(curl -sf "${NEXUS_URL}/service/rest/repository/browse/${REPO_NAME}/" || true)"
  VERSION_HTML="$(curl -sf "${NEXUS_URL}/service/rest/repository/browse/${REPO_NAME}/v0.4.0/" || true)"
  if [[ "${BASE_HTML}" == *"v0.4.0"* && "${BASE_HTML}" == *"v0.3.10"* && "${VERSION_HTML}" == *"vyper.0.4.0"* ]]; then
    echo "Nexus raw repository ${REPO_NAME} is ready"
    exit 0
  fi
  sleep 2
done

echo "Nexus browse index did not list the uploaded Vyper stubs" >&2
exit 1
