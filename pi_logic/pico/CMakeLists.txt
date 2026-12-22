# pi_logic front end: Raspberry Pi Pico 2 (RP2350) firmware.
#
#   export PICO_SDK_PATH=...    # https://github.com/raspberrypi/pico-sdk 2.x
#   cmake -S pi_logic/pico -B build/pico && cmake --build build/pico
#
# Produces build/pico/pi_logic_pico.uf2. PICO_BOARD defaults to pico2. The
# firmware uses no wireless or board-specific parts, so -DPICO_BOARD=pico_w and
# -DPICO_BOARD=pico (RP2040) build too, with a smaller ring and 25 MHz maximum.
cmake_minimum_required(VERSION 3.13)

if(NOT DEFINED PICO_BOARD)
  set(PICO_BOARD pico2)
endif()

if(NOT DEFINED ENV{PICO_SDK_PATH})
  message(FATAL_ERROR "Set PICO_SDK_PATH to your pico-sdk checkout")
endif()
include($ENV{PICO_SDK_PATH}/external/pico_sdk_import.cmake)

project(pi_logic_pico C CXX ASM)
set(CMAKE_C_STANDARD 11)
pico_sdk_init()

set(C_DIR ${CMAKE_CURRENT_LIST_DIR}/../c)
set(CJSON_DIR ${CMAKE_CURRENT_LIST_DIR}/../../pico/third_party/cJSON)

add_executable(pi_logic_pico
  main.c
  ${C_DIR}/lt_session.c
  ${C_DIR}/lt_trigger.c
  ${C_DIR}/lt_rle.c
  ${CJSON_DIR}/cJSON.c
)
pico_generate_pio_header(pi_logic_pico ${CMAKE_CURRENT_LIST_DIR}/lt_capture.pio)
target_include_directories(pi_logic_pico PRIVATE ${C_DIR} ${CJSON_DIR})
target_compile_definitions(pi_logic_pico PRIVATE
  PICO_STDIO_DEFAULT_CRLF=0
  LT_BOARD="${PICO_BOARD}"
  LT_HOT_IN_RAM=1
  PICO_STDIO_USB_CONNECT_WAIT_TIMEOUT_MS=0
)
target_link_libraries(pi_logic_pico pico_stdlib hardware_pio hardware_dma hardware_clocks hardware_pwm)
pico_enable_stdio_usb(pi_logic_pico 1)
pico_enable_stdio_uart(pi_logic_pico 0)
pico_add_extra_outputs(pi_logic_pico)
