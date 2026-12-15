# rb-radar-altimeter.
#
#   make test          unit and integration tests (no network, no Pi)
#   make check         compile every file + tests (+ node tests of the plate
#                      modules when node is installed): run before every commit
#   make replay        replay every flight log in ../../roastbeef/test-data
#   make run           run against tools/mock_bridge.py on 127.0.0.1:8080
#   sudo make deps     install the Debian packages it needs (on the RB-01)
#   sudo make install  install on the RB-01
#
# Runtime needs Python 3.11+, python3-aiohttp and python3-websockets: Debian
# packages, no pip, no virtualenv.

export ADDON_NAME   := rb-radar-altimeter
export ADDON_HOME   := /opt/addons/$(ADDON_NAME)
export STRATUX_HOME := /opt/stratux
export RB_SETTINGS  := /boot/firmware/rb
export WEB_NAME     := radaraltimeter
export OTA_NAME     := rbradaraltimeter

PKG     := rbradaraltimeter
UNIT    := rb-radar-altimeter-py.service
VERSION := $(shell cat ../ota/$(OTA_NAME).version 2>/dev/null || echo dev)
PYTHON  ?= python3

.PHONY: test check replay run deps install uninstall clean

test:
	$(PYTHON) -m unittest discover -s tests -t . -v

check:
	$(PYTHON) -m compileall -q $(PKG) tests ../tools
	@grep -q '__version__ = "$(VERSION)"' $(PKG)/__init__.py || \
		{ echo "$(PKG)/__init__.py __version__ differs from ../ota/$(OTA_NAME).version ($(VERSION))"; exit 1; }
	$(PYTHON) -m unittest discover -s tests -t .
	@if command -v node >/dev/null; then node --test ../tests/js/*.js; \
	else echo "node not found: skipping ../tests/js (the plate's pattern estimator)"; fi

replay:
	$(PYTHON) ../tools/replay_sqlite.py

run:
	$(PYTHON) -m $(PKG) --config ../config/$(ADDON_NAME).json --bridge http://127.0.0.1:8080

deps:
	apt-get install -y --no-install-recommends python3 python3-aiohttp python3-websockets

install:
	@$(PYTHON) -c "import aiohttp, websockets" 2>/dev/null || \
		{ echo "missing python3-aiohttp or python3-websockets: run 'sudo make deps'"; exit 1; }
	install -d $(ADDON_HOME) $(RB_SETTINGS) $(STRATUX_HOME)/www/RB-01/addons/js
	# code
	rm -rf $(ADDON_HOME)/$(PKG)
	cp -r $(PKG) $(ADDON_HOME)/
	find $(ADDON_HOME)/$(PKG) -name __pycache__ -prune -exec rm -rf {} +
	chmod -R a+rX $(ADDON_HOME)
	# configuration: never overwrite the builder's settings
	@if [ -f $(RB_SETTINGS)/$(ADDON_NAME).json ]; then \
		echo "keeping $(RB_SETTINGS)/$(ADDON_NAME).json, new default in $(ADDON_NAME).json.new"; \
		install -m 0644 ../config/$(ADDON_NAME).json $(RB_SETTINGS)/$(ADDON_NAME).json.new; \
	else \
		install -m 0644 ../config/$(ADDON_NAME).json $(RB_SETTINGS)/; \
	fi
	cd $(ADDON_HOME) && $(PYTHON) -c "from $(PKG).config import load; load('$(RB_SETTINGS)/$(ADDON_NAME).json')" \
		|| { echo "the configuration is invalid: not starting the service"; exit 1; }
	# the RB-01 plates radaraltimeter and radaraltimetersetup: <name>.html + .css in addons/, <name>.js in addons/js/
	install -m 0644 ../web/$(WEB_NAME).html ../web/$(WEB_NAME).css \
		../web/$(WEB_NAME)setup.html ../web/$(WEB_NAME)setup.css $(STRATUX_HOME)/www/RB-01/addons/
	install -m 0644 ../web/js/$(WEB_NAME).js ../web/js/$(WEB_NAME)setup.js ../web/js/patternestimator.js \
		$(STRATUX_HOME)/www/RB-01/addons/js/
	# version, read by the OTA
	echo $(VERSION) > $(STRATUX_HOME)/$(OTA_NAME).version
	# service
	install -m 0644 systemd/$(UNIT) /lib/systemd/system/
	systemctl daemon-reload
	systemctl enable --now $(UNIT)

uninstall:
	-systemctl disable --now $(UNIT)
	rm -f /lib/systemd/system/$(UNIT)
	systemctl daemon-reload
	rm -rf $(ADDON_HOME)/$(PKG)
	rm -f $(STRATUX_HOME)/www/RB-01/addons/$(WEB_NAME).html \
		$(STRATUX_HOME)/www/RB-01/addons/$(WEB_NAME).css \
		$(STRATUX_HOME)/www/RB-01/addons/$(WEB_NAME)setup.html \
		$(STRATUX_HOME)/www/RB-01/addons/$(WEB_NAME)setup.css \
		$(STRATUX_HOME)/www/RB-01/addons/js/$(WEB_NAME).js \
		$(STRATUX_HOME)/www/RB-01/addons/js/$(WEB_NAME)setup.js \
		$(STRATUX_HOME)/www/RB-01/addons/js/patternestimator.js \
		$(STRATUX_HOME)/$(OTA_NAME).version
	@echo "kept $(RB_SETTINGS)/$(ADDON_NAME).json"

clean:
	find . -name __pycache__ -prune -exec rm -rf {} +
