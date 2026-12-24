# Sony A7R3 / ILCE-7RM3 (CXD90045, ARMv7-A) fastboot stage 2 payload.

CROSS_COMPILE ?= arm-none-eabi-
CC      := $(CROSS_COMPILE)gcc
LD      := $(CROSS_COMPILE)ld
OBJCOPY := $(CROSS_COMPILE)objcopy
SIZE    := $(CROSS_COMPILE)size
PYTHON  ?= python

TARGET     := stage2-fastboot-flash
BUILD      ?= build-flash
EXTRA_DEFS ?= -DHAVE_FLASH=1

CFLAGS  := -march=armv7-a -mthumb -mfloat-abi=soft \
           -mno-unaligned-access -ffreestanding -fno-builtin \
           -fno-stack-protector -fno-pic -fno-common \
           -fno-asynchronous-unwind-tables -fno-unwind-tables \
           -fno-tree-loop-distribute-patterns \
           -ffunction-sections -fdata-sections \
           -Os -g -std=gnu11 -Wall -Wextra -Werror -Wno-unused-parameter -Iinclude \
           -DHAVE_FETCH \
           $(EXTRA_DEFS)

LDFLAGS := -T link.ld -nostdlib --gc-sections -Map=$(BUILD)/$(TARGET).map \
           --build-id=none

SRCS_C := $(wildcard src/*.c)
SRCS_S := $(wildcard src/*.S)
OBJS   := $(patsubst src/%.S,$(BUILD)/%.o,$(SRCS_S)) \
          $(patsubst src/%.c,$(BUILD)/%.o,$(SRCS_C))

.PHONY: all clean size check-abi test check-image

all: $(BUILD)/$(TARGET).bin

$(BUILD)/$(TARGET).bin: $(BUILD)/$(TARGET).elf
	$(OBJCOPY) -O binary $< $@
	@$(PYTHON) -c "import pathlib,sys; p=pathlib.Path(sys.argv[1]); print(f'=== {p}: {p.stat().st_size} bytes ===')" $@

$(BUILD)/$(TARGET).elf: $(OBJS) link.ld
	$(LD) $(LDFLAGS) -o $@ $(OBJS)

$(BUILD)/%.o: src/%.c $(wildcard include/*.h) | $(BUILD)
	$(CC) $(CFLAGS) -c -o $@ $<

$(BUILD)/%.o: src/%.S | $(BUILD)
	$(CC) $(CFLAGS) -c -o $@ $<

$(BUILD):
	$(PYTHON) -c "import pathlib,sys; pathlib.Path(sys.argv[1]).mkdir(parents=True, exist_ok=True)" $(BUILD)

size: $(BUILD)/$(TARGET).elf
	$(SIZE) -A $<

clean:
	$(PYTHON) -c "import pathlib,shutil,sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" $(BUILD)

check-abi:
	@echo "ABI is pinned in include/usb_link.h and recovery_tool/ram_payloads.py"

test:
	@echo "Run python -m unittest tests.test_m3_capacity_payload from repository root"

check-image: all
	@echo "Validate asset hash with recovery_tool.ram_payloads.load_pair('ILCE-7M3')"
