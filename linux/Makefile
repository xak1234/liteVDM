CC ?= cc
CPPFLAGS += -D_FORTIFY_SOURCE=2
CFLAGS ?= -O2
CFLAGS += -std=c11 -Wall -Wextra -Wpedantic -Werror -Wformat=2 -fstack-protector-strong -fPIE
LDFLAGS += -pie -Wl,-z,relro,-z,now
LDLIBS += -lX11
OUT ?= ../dist/liteVDM-linux-x86_64

.PHONY: all
all: $(OUT)

$(OUT): litevdm.c Makefile
	mkdir -p "$(dir $(OUT))"
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(LDFLAGS) $(LDLIBS) -o "$@"
