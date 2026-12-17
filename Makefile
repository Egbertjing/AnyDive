PYTHON ?= python3

.PHONY: help mac dmg apk mobile rua test test-desktop test-mobile test-rua
help:
	@echo "AnyDive: mac, dmg  |  AndroidWorld: apk, mobile  |  Robotics: rua  |  Checks: test, test-desktop, test-mobile, test-rua"

mac:
	npm --prefix anydive run pack:mac

dmg:
	npm --prefix anydive run dmg:mac

apk:
	./mobile_anydive/android_app/build.sh

mobile:
	$(PYTHON) -m mobile_anydive $(ARGS)

rua:
	$(PYTHON) -m benchmarks $(or $(ARGS),list)

test: test-desktop test-mobile test-rua

test-desktop:
	npm --prefix anydive test

test-mobile:
	$(PYTHON) -B -m unittest discover -s mobile_anydive -t . -q

test-rua:
	$(PYTHON) -B -m unittest discover -s benchmarks/tests -q
