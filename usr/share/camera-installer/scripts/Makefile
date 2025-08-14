VERSION := $(shell cat VERSION)

.PHONY: help env-check wizard install-driver port-all port-gc2093 port-imx675 uninstall rollback \
        switch-gc2093 switch-imx675

help:
	@echo "Usage: make <target>"
	@echo "Available targets: help, env-check, wizard, install-driver, port-all, port-gc2093, port-imx675, uninstall, rollback, switch-gc2093, switch-imx675"

env-check:
	@bash scripts/env_check.sh

wizard:
	@bash scripts/wizard.sh

install-driver:
	@bash scripts/install_driver.sh $(SENSOR)

port-all:
	@bash scripts/one_click.sh all

port-gc2093:
	@bash scripts/install_driver.sh gc2093

port-imx675:
	@bash scripts/install_driver.sh imx675

uninstall:
	@bash scripts/one_click.sh uninstall

rollback:
	@bash scripts/one_click.sh rollback

switch-gc2093:
	@bash scripts/switch_sensor.sh gc2093

switch-imx675:
	@bash scripts/switch_sensor.sh imx675
