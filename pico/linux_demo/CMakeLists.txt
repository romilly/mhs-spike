# Builds dc_pico and a demo device for Linux, so the library can be tested
# against the real device-connect Python packages without any hardware.
#
#   cmake -S pico/linux_demo -B build/linux_demo && cmake --build build/linux_demo
#
# zenoh-pico is fetched at the version that matches eclipse-zenoh 1.10.2. To
# use a local checkout, pass -DFETCHCONTENT_SOURCE_DIR_ZENOHPICO=/path/to/zenoh-pico.
cmake_minimum_required(VERSION 3.16)
project(dc_pico_linux_demo C)

set(CMAKE_C_STANDARD 11)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

include(FetchContent)
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
set(BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
set(BUILD_TOOLS OFF CACHE BOOL "" FORCE)
FetchContent_Declare(zenohpico
  GIT_REPOSITORY https://github.com/eclipse-zenoh/zenoh-pico.git
  GIT_TAG 1.10.2
  GIT_SHALLOW TRUE
)
FetchContent_MakeAvailable(zenohpico)

add_subdirectory(../dc_pico ${CMAKE_BINARY_DIR}/dc_pico)

add_executable(dc_linux_demo main.c)
target_link_libraries(dc_linux_demo dc_pico)
target_compile_options(dc_linux_demo PRIVATE -Wall -Wextra)
target_compile_options(dc_pico PRIVATE -Wall -Wextra)
