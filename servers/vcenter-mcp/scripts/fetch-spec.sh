#!/usr/bin/env bash
# Populate ./specs with the vSphere Automation OpenAPI documents.
#
# Two sources, in order of preference:
#   1. The Broadcom-published VCF API specification bundle (matches your VCF
#      release exactly and works for air-gapped builds once downloaded once).
#   2. The vCenter appliance's own Developer Center download, if reachable.
set -euo pipefail

DEST="${DEST:-./specs}"
VCF_VERSION="${VCF_VERSION:-9.1.0.0}"
mkdir -p "$DEST"

echo "==> Option 1: Broadcom VCF ${VCF_VERSION} OpenAPI bundle"
echo "    Download the zip from either of these, then unzip the vSphere"
echo "    automation specs into ${DEST}:"
echo "      https://developer.broadcom.com/sdks/vcf-api-specification/latest/"
echo "      https://github.com/vmware/vcf-api-specs  (specifications/vsphere/openapi/automation/)"
echo
echo "    git clone --depth 1 https://github.com/vmware/vcf-api-specs /tmp/vcf-api-specs"
echo "    cp /tmp/vcf-api-specs/specifications/vsphere/openapi/automation/*.yaml ${DEST}/"
echo

if [[ -n "${VC_HOST:-}" ]]; then
  echo "==> Option 2: pulling from the appliance at ${VC_HOST}"
  CURL=(curl -sS --fail-with-body)
  [[ "${VC_VERIFY_SSL:-true}" == "false" ]] && CURL+=(-k)
  [[ -n "${VC_CA_BUNDLE:-}" ]] && CURL+=(--cacert "${VC_CA_BUNDLE}")

  for candidate in \
      "/api/vcenter/openapi" \
      "/apiexplorer/openapi/vcenter.json" \
      "/rest/com/vmware/vapi/metadata/metamodel/component"; do
    url="https://${VC_HOST}${candidate}"
    if "${CURL[@]}" -o "${DEST}/appliance-spec.json" "$url" 2>/dev/null; then
      echo "    fetched ${url} -> ${DEST}/appliance-spec.json"
      break
    fi
    echo "    ${candidate} not available on this build"
  done
fi

echo
echo "==> Verifying what is indexable"
PYTHONPATH=src python3 -m vcenter_mcp.server --check --spec-source "$DEST"
