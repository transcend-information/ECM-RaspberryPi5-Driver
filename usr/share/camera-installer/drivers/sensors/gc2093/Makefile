# drivers/sensors/gc2093/Makefile

# 1. 參數設定
obj-m := gc2093.o 
KBUILD := /lib/modules/$(shell uname -r)/build

# 2. 預設 target：一次做 module + dtbo
.PHONY: all
all: driver dts

# 3. 編譯並安裝 kernel module
.PHONY: driver
driver:
	@echo "[gc2093] Build module"
	$(MAKE) -C $(KBUILD) M=$(PWD) modules
	@if [ -f gc2093.ko.xz ]; then sudo rm gc2093.ko.xz; fi
	xz -k gc2093.ko
	sudo cp gc2093.ko.xz /lib/modules/$(shell uname -r)/kernel/drivers/media/i2c/
	sudo depmod

# 4. 編譯並安裝 device-tree overlay
.PHONY: dts
dts:
	@echo "[gc2093] Build DTBO"
	dtc -@ -I dts -O dtb -o gc2093.dtbo gc2093.dts
	sudo cp gc2093.dtbo /boot/overlays/

# 5. 清理中間檔
.PHONY: clean
clean:
	@echo "[gc2093] Clean"
	$(MAKE) -C $(KBUILD) M=$(PWD) clean
	@rm -f *.dtbo
