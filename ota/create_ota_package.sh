#!/bin/bash
# Build the OTA package ON THE RB-01, from the installed files (as RB-01's own
# ota/create_ota_package.sh does). Run it after `make install`:
#
#     cd ota && ./create_ota_package.sh
#
# The configuration in /boot/firmware/rb is left out on purpose: an update must
# not overwrite the builder's settings.
#
# OTA_ROOT (default /) packages a staged tree instead of the installed files:
# ota/build_release.sh uses it to build the same package in CI.
set -euo pipefail
OTA_PACKAGE_NAME="rbradaraltimeter"
OTA_VERSION=$(cat ${OTA_PACKAGE_NAME}.version)
OTA_DATE=$(date +%Y%m%d)
OTA_FILE_NAME="${OTA_PACKAGE_NAME}-${OTA_VERSION}-${OTA_DATE}.tgz"
OTA_SERVICE_NAME="rb-radar-altimeter-py"
WEB_NAME="radaraltimeter"
STRATUX_PATH="/opt/stratux"
SYSTEMD_PATH="/lib/systemd/system"
RB_ADDON_PATH="/opt/addons/rb-radar-altimeter"
OTA_ROOT="${OTA_ROOT:-/}"

# Paths relative to OTA_ROOT: the same entries as tar's own stripping of the leading /.
tar -czf "${OTA_FILE_NAME}" -C "${OTA_ROOT}" \
    "${SYSTEMD_PATH#/}/${OTA_SERVICE_NAME}.service" \
    "${RB_ADDON_PATH#/}" \
    "${STRATUX_PATH#/}/www/RB-01/addons/${WEB_NAME}.html" \
    "${STRATUX_PATH#/}/www/RB-01/addons/${WEB_NAME}.css" \
    "${STRATUX_PATH#/}/www/RB-01/addons/${WEB_NAME}setup.html" \
    "${STRATUX_PATH#/}/www/RB-01/addons/${WEB_NAME}setup.css" \
    "${STRATUX_PATH#/}/www/RB-01/addons/js/${WEB_NAME}.js" \
    "${STRATUX_PATH#/}/www/RB-01/addons/js/${WEB_NAME}setup.js" \
    "${STRATUX_PATH#/}/www/RB-01/addons/js/patternestimator.js" \
    "${STRATUX_PATH#/}/${OTA_PACKAGE_NAME}.version"
echo "${OTA_FILE_NAME}"
