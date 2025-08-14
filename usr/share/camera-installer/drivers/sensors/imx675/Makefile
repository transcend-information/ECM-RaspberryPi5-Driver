# drivers/sensors/imx675/Makefile

# 1. 參數設定
obj-m := imx675.o
KBUILD := /lib/modules/$(shell uname -r)/build

# 2. 預設 target：一次做 module + dtbo
.PHONY: all
all: driver dts

# 3. 編譯並安裝 kernel module
.PHONY: driver
driver:
	@echo "[imx675] Build module"
	$(MAKE) -C $(KBUILD) M=$(PWD) modules
	@if [ -f imx675.ko.xz ]; then sudo rm imx675.ko.xz; fi
	xz -k imx675.ko
	sudo cp imx675.ko.xz /lib/modules/$(shell uname -r)/kernel/drivers/media/i2c/
	sudo depmod

# 4. 編譯並安裝 device-tree overlay
.PHONY: dts
dts:
	@echo "[imx675] Build DTBO"
	dtc -@ -I dts -O dtb -o imx675.dtbo imx675.dts
	sudo cp imx675.dtbo /boot/overlays/

# 5. 清理中間檔
.PHONY: clean
clean:
	@echo "[imx675] Clean"
	$(MAKE) -C $(KBUILD) M=$(PWD) clean
	@rm -f *.dtbo
