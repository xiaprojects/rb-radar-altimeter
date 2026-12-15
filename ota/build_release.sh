#!/bin/bash
# Build the OTA package OFF the RB-01: stage the files where `make install` puts
# them, under a temporary root, and package that tree with create_ota_package.sh.
# The CI release job runs it; it works on any Linux computer too.
#
#     ota/build_release.sh [OUTDIR]
#
# Prints the path of the package. Files are owned by root in the archive, as on
# the RB-01. Keep the layout in step with the install target of python/Makefile.
set -euo pipefail
umask 022
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTDIR="$(mkdir -p "${1:-${ROOT_DIR}/dist}" && cd "${1:-${ROOT_DIR}/dist}" && pwd)"

ADDON_NAME="rb-radar-altimeter"
OTA_NAME="rbradaraltimeter"
WEB_NAME="radaraltimeter"
PKG="rbradaraltimeter"
VERSION=$(cat "${ROOT_DIR}/ota/${OTA_NAME}.version")

STAGE=$(mktemp -d)
trap 'rm -rf "${STAGE}"' EXIT
ADDON_HOME="${STAGE}/opt/addons/${ADDON_NAME}"
STRATUX_HOME="${STAGE}/opt/stratux"
SYSTEMD="${STAGE}/lib/systemd/system"
install -d "${ADDON_HOME}" "${SYSTEMD}" "${STRATUX_HOME}/www/RB-01/addons/js"

grep -q "__version__ = \"${VERSION}\"" "${ROOT_DIR}/python/${PKG}/__init__.py" || \
  { echo "python/${PKG}/__init__.py __version__ differs from ${VERSION}" >&2; exit 1; }
cp -r "${ROOT_DIR}/python/${PKG}" "${ADDON_HOME}/"
find "${ADDON_HOME}/${PKG}" -name __pycache__ -prune -exec rm -rf {} +
chmod -R a+rX "${ADDON_HOME}"

install -m 0644 "${ROOT_DIR}/python/systemd/${ADDON_NAME}-py.service" "${SYSTEMD}/"
install -m 0644 "${ROOT_DIR}/web/${WEB_NAME}.html" "${ROOT_DIR}/web/${WEB_NAME}.css" \
  "${ROOT_DIR}/web/${WEB_NAME}setup.html" "${ROOT_DIR}/web/${WEB_NAME}setup.css" \
  "${STRATUX_HOME}/www/RB-01/addons/"
install -m 0644 "${ROOT_DIR}/web/js/${WEB_NAME}.js" "${ROOT_DIR}/web/js/${WEB_NAME}setup.js" \
  "${ROOT_DIR}/web/js/patternestimator.js" "${STRATUX_HOME}/www/RB-01/addons/js/"
echo "${VERSION}" > "${STRATUX_HOME}/${OTA_NAME}.version"

# create_ota_package.sh reads the version file from, and writes to, its own folder.
WORK=$(mktemp -d)
trap 'rm -rf "${STAGE}" "${WORK}"' EXIT
cp "${ROOT_DIR}/ota/create_ota_package.sh" "${ROOT_DIR}/ota/${OTA_NAME}.version" "${WORK}/"
FILE=$(cd "${WORK}" && TAR_OPTIONS="--owner=0 --group=0 --numeric-owner" \
  OTA_ROOT="${STAGE}" ./create_ota_package.sh)
mv "${WORK}/${FILE}" "${OUTDIR}/"
echo "${OUTDIR}/${FILE}"
