#!/usr/bin/env bash
# Offline builder for AzBrief Enterprise App Service (Linux) + KT customer deployment kits.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
APP_SLUG="azbrief"
PYTHON_VERSION="${PYTHON_VERSION:-3.12}"
PYTHON_BIN="${PYTHON:-python3}"
[ -x "$ROOT/.venv/bin/python" ] && PYTHON_BIN="$ROOT/.venv/bin/python"
OUTPUT_PATH=""
ORYX_BUILD=0
INCLUDE_KIT=0
DISPATCHER_SCHEDULE="0 */5 * * * *"

while [ $# -gt 0 ]; do
  case "$1" in
    --output|-o) OUTPUT_PATH="$2"; shift 2 ;;
    --python-version) PYTHON_VERSION="$2"; shift 2 ;;
    --dispatcher-schedule) DISPATCHER_SCHEDULE="$2"; shift 2 ;;
    --oryx-build) ORYX_BUILD=1; shift ;;
    --include-deploy-kit) INCLUDE_KIT=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -z "$OUTPUT_PATH" ] && OUTPUT_PATH="$ROOT/artifacts/appservice/${APP_SLUG}.zip"
mkdir -p "$(dirname "$OUTPUT_PATH")"

PKG_ARGS=(-m scripts.package_appservice --output "$OUTPUT_PATH" --dispatcher-schedule "$DISPATCHER_SCHEDULE" --python-version "$PYTHON_VERSION")
[ "$ORYX_BUILD" -eq 0 ] && PKG_ARGS+=(--vendor-dependencies)
(cd "$ROOT" && "$PYTHON_BIN" "${PKG_ARGS[@]}")

HASH="$("$PYTHON_BIN" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest().lower())' "$OUTPUT_PATH")"
printf '%s  %s\n' "$HASH" "$(basename "$OUTPUT_PATH")" > "${OUTPUT_PATH}.sha256"
echo "Package ready: $OUTPUT_PATH (sha256=${HASH:0:12}...)"

if [ "$INCLUDE_KIT" -eq 1 ]; then
  if command -v az >/dev/null 2>&1; then
    az bicep build --file "$HERE/main.bicep" --outfile "$HERE/azuredeploy.json" >/dev/null 2>&1 || true
    cp -f "$HERE/azuredeploy.json" "$HERE/main.json"
  fi
  OUT_DIR="$(dirname "$OUTPUT_PATH")"
  HOSTED_PKG="$OUT_DIR/${APP_SLUG}-hosted-source.pkg"
  (cd "$ROOT" && "$PYTHON_BIN" -m scripts.export_foundry_kit_assets --prompt-json "$HERE/foundry-prompt-agents.json" --hosted-zip "$HOSTED_PKG")
  [ -f "$ROOT/scripts/recreate_kt_foundry.ps1" ] && cp -f "$ROOT/scripts/recreate_kt_foundry.ps1" "$HERE/Recreate-KtFoundry.ps1"
  KIT_ZIP="$OUT_DIR/${APP_SLUG}-customer-kit.zip"
  "$PYTHON_BIN" - "$HERE" "$OUTPUT_PATH" "$HASH" "$KIT_ZIP" "$HOSTED_PKG" <<'PY'
import pathlib, sys, time, zipfile
here, app_zip, sha, kit_zip, hosted_pkg = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3], pathlib.Path(sys.argv[4]), pathlib.Path(sys.argv[5])
now_utc = time.gmtime()[:6]
files = [
    ("azbrief.zip", app_zip.read_bytes(), 0o100644),
    ("azbrief.zip.sha256", f"{sha}  azbrief.zip\n".encode("utf-8"), 0o100644),
]
if hosted_pkg.is_file():
    files.append((hosted_pkg.name, hosted_pkg.read_bytes(), 0o100644))
recreate_ps1 = here / "Recreate-KtFoundry.ps1"
if recreate_ps1.is_file():
    files.append(("recreate_kt_foundry.ps1", recreate_ps1.read_bytes(), 0o100644))
for name in (
    "Deploy-AppService.ps1",
    "Recreate-KtFoundry.ps1",
    "foundry-prompt-agents.json",
    "deploy-appservice.sh",
    "deploy.config.example.json",
    "azuredeploy.json",
    "main.bicep",
    "shared-private-endpoints.bicep",
    "storage-setup.bicep",
    "keyvault-setup.bicep",
    "CUSTOMER_DEPLOY_KO.md",
):
    p = here / name
    if p.is_file():
        raw = p.read_bytes().replace(b"\r\n", b"\n") if name.endswith(".sh") else p.read_bytes()
        files.append((name, raw, 0o100755 if name.endswith(".sh") else 0o100644))
with zipfile.ZipFile(kit_zip, "w", zipfile.ZIP_DEFLATED) as zf:
    for arc, data, mode in sorted(files, key=lambda x: x[0]):
        zi = zipfile.ZipInfo(arc, date_time=now_utc)
        zi.create_system = 3
        zi.external_attr = mode << 16
        zi.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(zi, data)
PY
  echo "Customer deployment kit ready: $KIT_ZIP"
fi
