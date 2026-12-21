# dc_pico: Device Connect device runtime on zenoh-pico.
#
# Include with add_subdirectory() after the zenoh-pico target exists. Set
# DC_PICO_ZENOH_TARGET if your zenoh-pico target is not called zenohpico::lib.
cmake_minimum_required(VERSION 3.13)

set(DC_PICO_ZENOH_TARGET "zenohpico::lib" CACHE STRING "zenoh-pico target to link dc_pico against")
set(DC_PICO_CJSON_DIR "${CMAKE_CURRENT_LIST_DIR}/../third_party/cJSON")

add_library(dc_pico STATIC
  ${CMAKE_CURRENT_LIST_DIR}/src/dc_pico.c
  ${DC_PICO_CJSON_DIR}/cJSON.c
)
target_include_directories(dc_pico PUBLIC
  ${CMAKE_CURRENT_LIST_DIR}/include
  ${DC_PICO_CJSON_DIR}
)
target_link_libraries(dc_pico PUBLIC ${DC_PICO_ZENOH_TARGET})
