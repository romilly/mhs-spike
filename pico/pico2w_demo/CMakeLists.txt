# Device Connect demo firmware for the Raspberry Pi Pico 2 W (also builds for Pico W).
#
#   export PICO_SDK_PATH=...           # https://github.com/raspberrypi/pico-sdk
#   export FREERTOS_KERNEL_PATH=...    # https://github.com/FreeRTOS/FreeRTOS-Kernel
#   cmake -S pico/pico2w_demo -B build/pico2w -DWIFI_SSID=... -DWIFI_PASSWORD=...
#   cmake --build build/pico2w
#
# Then hold BOOTSEL, plug the board in and copy build/pico2w/dc_pico2w_demo.uf2 to it.
#
# Layout follows zenoh-pico's examples/rpi_pico; FreeRTOSConfig.h, lwipopts.h and
# FreeRTOS_Kernel_import.cmake are copied from there.
cmake_minimum_required(VERSION 3.13)

set(PICO_BOARD "pico2_w" CACHE STRING "Board: pico_w or pico2_w")
set(WIFI_SSID "" CACHE STRING "Wi-Fi SSID")
set(WIFI_PASSWORD "" CACHE STRING "Wi-Fi password")
set(DC_DEVICE_ID "" CACHE STRING "Device id (default: pico-<board unique id>)")
set(DC_LISTEN "tcp/0.0.0.0:7447" CACHE STRING "Zenoh listen endpoint (peer mode)")
set(DC_LOCATION "" CACHE STRING "Optional location, e.g. home/office/desk")

if(NOT DEFINED ENV{PICO_SDK_PATH})
  message(FATAL_ERROR "Set PICO_SDK_PATH to your pico-sdk checkout")
endif()
include($ENV{PICO_SDK_PATH}/external/pico_sdk_import.cmake)
include(FreeRTOS_Kernel_import.cmake)

project(dc_pico2w_demo C CXX ASM)
set(CMAKE_C_STANDARD 11)
pico_sdk_init()

# zenoh-pico, configured for the rpi_pico platform. Same version as eclipse-zenoh 1.10.2.
include(FetchContent)
set(BUILD_SHARED_LIBS OFF)
set(ZP_PLATFORM "rpi_pico" CACHE STRING "" FORCE)
set(BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
set(BUILD_TOOLS OFF CACHE BOOL "" FORCE)
# Presence messages carry the full capability description; allow them to grow.
set(FRAG_MAX_SIZE 8192 CACHE STRING "" FORCE)
set(Z_FEATURE_LINK_SERIAL 0 CACHE STRING "" FORCE)
add_compile_definitions(LWIP_TIMEVAL_PRIVATE=0)
FetchContent_Declare(zenohpico
  GIT_REPOSITORY https://github.com/eclipse-zenoh/zenoh-pico.git
  GIT_TAG 1.10.2
  GIT_SHALLOW TRUE
)
FetchContent_MakeAvailable(zenohpico)

target_link_libraries(zenohpico_static PRIVATE
  pico_stdlib
  pico_rand
  hardware_uart
  FreeRTOS-Kernel-Heap4
  pico_cyw43_arch_lwip_sys_freertos
)
target_include_directories(zenohpico_static PRIVATE ${CMAKE_CURRENT_LIST_DIR}/include)

set(DC_PICO_ZENOH_TARGET "zenohpico_static" CACHE STRING "" FORCE)
add_subdirectory(../dc_pico ${CMAKE_BINARY_DIR}/dc_pico)
# zenoh-pico's rpi_pico headers include FreeRTOS and lwIP headers.
target_link_libraries(dc_pico PUBLIC pico_stdlib FreeRTOS-Kernel-Heap4 pico_cyw43_arch_lwip_sys_freertos)
target_include_directories(dc_pico PUBLIC ${CMAKE_CURRENT_LIST_DIR}/include)

add_executable(dc_pico2w_demo main.c)
target_compile_definitions(dc_pico2w_demo PRIVATE
  WIFI_SSID="${WIFI_SSID}"
  WIFI_PASSWORD="${WIFI_PASSWORD}"
  DC_DEVICE_ID="${DC_DEVICE_ID}"
  DC_LISTEN="${DC_LISTEN}"
  DC_LOCATION="${DC_LOCATION}"
)
target_include_directories(dc_pico2w_demo PRIVATE ${CMAKE_CURRENT_LIST_DIR}/include)
target_link_libraries(dc_pico2w_demo
  dc_pico
  pico_stdlib
  pico_unique_id
  hardware_adc
  FreeRTOS-Kernel-Heap4
  pico_cyw43_arch_lwip_sys_freertos
)
pico_enable_stdio_usb(dc_pico2w_demo 1)
pico_enable_stdio_uart(dc_pico2w_demo 0)
pico_add_extra_outputs(dc_pico2w_demo)
