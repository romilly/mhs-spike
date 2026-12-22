# Builds the C side of pi_logic as a shared library that Python loads with ctypes.
# The library builds on any Linux host; only la_dma needs a Pi to run.

CC ?= gcc
CFLAGS ?= -O2 -Wall -Wextra -std=c11 -Ic -D_DEFAULT_SOURCE -fPIC
LIB = src/pi_logic/liblogic.so
SRC = c/la_core.c c/la_dma.c c/lt_trigger.c c/lt_rle.c
HDR = c/la_core.h c/la_dma.h c/lt_trigger.h c/lt_rle.h

CJSON = ../pico/third_party/cJSON
SIM = build/lt_sim
SIM_SRC = sim/sim_main.c c/lt_session.c c/lt_trigger.c c/lt_rle.c $(CJSON)/cJSON.c

all: $(LIB) $(SIM)

# The front end's session code on Linux with a simulated signal, for tests.
$(SIM): $(SIM_SRC) c/lt_session.h c/lt_trigger.h c/lt_rle.h
	@mkdir -p build
	$(CC) -O2 -Wall -Wextra -std=c11 -D_DEFAULT_SOURCE -Ic -I$(CJSON) -o $@ $(SIM_SRC)

$(LIB): $(SRC) $(HDR)
	$(CC) $(CFLAGS) -shared -o $@ $(SRC)

clean:
	rm -rf $(LIB) build

.PHONY: all clean
