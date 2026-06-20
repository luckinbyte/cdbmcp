cmake_minimum_required(VERSION 3.20)
project(gdbwin_target CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(MSVC)
    # Full debug info + a matching PDB, no optimizations.
    add_compile_options(/Zi /Od /GR /EHsc /utf-8)
endif()

add_executable(target target.cpp)
target_compile_definitions(target PRIVATE _CRT_SECURE_NO_WARNINGS)

if(MSVC)
    set_target_properties(target PROPERTIES
        LINK_FLAGS "/DEBUG:FULL"
        COMPILE_PDB_NAME ${PROJECT_NAME}.pdb
    )
endif()
