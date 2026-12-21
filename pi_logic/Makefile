# Builds the C side of pi_logic as a shared library that Python loads with ctypes.
# The library builds on any Linux host; only la_dma needs a Pi to run.

CC ?= gcc
CFLAGS ?= -O2 -Wall -Wextra -std=c11 -D_DEFAULT_SOURCE -fPIC
LIB = src/pi_logic/liblogic.so
SRC = c/la_core.c c/la_dma.c
HDR = c/la_core.h c/la_dma.h

all: $(LIB)

$(LIB): $(SRC) $(HDR)
	$(CC) $(CFLAGS) -shared -o $@ $(SRC)

clean:
	rm -f $(LIB)

.PHONY: all clean
