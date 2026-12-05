cmake_minimum_required(VERSION 3.16)
# Kept separate from E2SIM: identical ASN.1 runtime symbol names must stay local.
set(codec_source_dir "${CMAKE_CURRENT_SOURCE_DIR}/src")
file(STRINGS "${codec_source_dir}/build-sources.list" codec_relative_sources)
set(codec_sources "${codec_source_dir}/ngap_codec.c")
foreach(relative_source IN LISTS codec_relative_sources)
  if(relative_source MATCHES "(^/|(^|/)\\.\\.(/|$))")
    message(FATAL_ERROR "Unsafe NGAP source path: ${relative_source}")
  endif()
  if(NOT EXISTS "${codec_source_dir}/${relative_source}")
    message(FATAL_ERROR "Missing NGAP source: ${relative_source}")
  endif()
  list(APPEND codec_sources "${codec_source_dir}/${relative_source}")
endforeach()
add_library(ngapcodec SHARED ${codec_sources})
set_target_properties(ngapcodec PROPERTIES C_STANDARD 11 C_EXTENSIONS ON
  POSITION_INDEPENDENT_CODE ON LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")
# The parent adds E2SIM's ASN.1 headers globally. Prefer this runtime's headers
# (including its APER-only asn_config.h) to avoid shared include-guard collisions.
target_include_directories(ngapcodec BEFORE PRIVATE "${codec_source_dir}"
  "${codec_source_dir}/asn1c-common" "${codec_source_dir}/standalone-shim")
target_link_options(ngapcodec PRIVATE
  "LINKER:--version-script=${codec_source_dir}/ngap_codec.map" "LINKER:--no-undefined")
set_property(TARGET ngapcodec APPEND PROPERTY LINK_DEPENDS "${codec_source_dir}/ngap_codec.map")

# mmwave's exported link interface references this source-built target. Keep it
# in the same export set so installed ns-3 consumers can resolve the dependency.
install(TARGETS ngapcodec
  EXPORT ns3ExportTargets
  ARCHIVE DESTINATION "${CMAKE_INSTALL_LIBDIR}"
  LIBRARY DESTINATION "${CMAKE_INSTALL_LIBDIR}"
  RUNTIME DESTINATION "${CMAKE_INSTALL_LIBDIR}")
