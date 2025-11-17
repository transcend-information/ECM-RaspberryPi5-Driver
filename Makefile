# Makefile
# Makefile
VERSION := $(shell cat VERSION)
LIBCAMERA_TAG := v0.5.2+rpt20250903

.PHONY: help env-check wizard port-all port-gc2093 port-imx675 uninstall rollback \
        clean release deb VERSION

help:
	@echo "camera-installer $(VERSION) (libcamera $(LIBCAMERA_TAG))"
	@echo "Usage: make <target>"
	@echo ""
	@echo "  help            Show this message"
	@echo "  env-check       Check build/runtime environment"
	@echo "  wizard          Launch interactive wizard (whiptail UI)"
	@echo "  port-all        Install libcamera and all supported drivers"
	@echo "  port-gc2093     Install GC2093 driver only"
	@echo "  port-imx675     Install IMX675 driver only"
	@echo "  uninstall       Uninstall all drivers and overlays"
	@echo "  rollback        Roll back libcamera to backed-up version"
	@echo "  deb             Build Debian package: camera-installer_$(VERSION)_arm64.deb"
	@echo "  release         Create source tar.gz and Debian package for release"

env-check:
	@bash usr/share/camera-installer/scripts/env_check.sh

wizard:
	@bash /usr/bin/camera-wizard

port-all:
	@bash usr/share/camera-installer/scripts/one_click.sh all

port-gc2093:
	@bash usr/share/camera-installer/scripts/install_driver.sh gc2093

port-imx675:
	@bash usr/share/camera-installer/scripts/install_driver.sh imx675

install-driver:
	@bash usr/share/camera-installer/scripts/install_driver.sh $(SENSOR)
switch-gc2093:
	@bash usr/share/camera-installer/scripts/switch_sensor.sh gc2093
switch-imx675:
	@bash usr/share/camera-installer/scripts/switch_sensor.sh imx675

uninstall:
	@bash usr/share/camera-installer/scripts/one_click.sh uninstall

rollback:
	@bash usr/share/camera-installer/scripts/one_click.sh rollback

clean:
	@echo "--- Cleaning old artifacts ---"
	@rm -f camera-installer-$(VERSION).tar.gz camera-installer_$(VERSION)_arm64.deb
	@rm -rf package
	@rm -rf usr/share/camera-installer/Log/*
	@echo "Done."

release: 
	@rm -f camera-installer-$(VERSION).tar.gz
	@echo "--- Creating tarball camera-installer-$(VERSION).tar.gz ---"
	@tar czvf camera-installer-$(VERSION).tar.gz \
		VERSION README.md CHANGELOG.md Makefile \
		debian usr

deb: release
	@echo "--- Staging files into package/ ---"
	@rm -rf package
	@mkdir -p package/DEBIAN
	@cp -a debian/* package/DEBIAN/
	@chmod 755 package/DEBIAN/postinst package/DEBIAN/prerm

	@cp -a usr package/
	@echo "--- Building Debian package ---"
	@dpkg-deb --build package camera-installer_$(VERSION)_arm64.deb
	@rm -rf package
	@echo "Debian package: camera-installer_$(VERSION)_arm64.deb"

info:
	@echo "camera-installer version : $(VERSION)"
	@echo "libcamera base version   : $(LIBCAMERA_TAG)"

VERSION:
	@echo $(VERSION)
	
