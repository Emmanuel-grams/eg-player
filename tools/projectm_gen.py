"""What projectM's CMake would generate before compiling, for tools/build_projectm.ps1 (which compiles without CMake):
the export and version headers, a config header, and the shaders written into C++ the way its two Generate*.cmake scripts do.

    python -I tools/projectm_gen.py <projectM source> <folder to write into>
"""
import os
import re
import sys

MILKDROP_SHADERS = ("Blur1FragmentShaderGlsl330.frag", "Blur2FragmentShaderGlsl330.frag", "BlurVertexShaderGlsl330.vert",
                    "PresetCompVertexShaderGlsl330.vert", "PresetMotionVectorsVertexShaderGlsl330.vert",
                    "PresetShaderHeaderGlsl330.inc", "PresetWarpFragmentShaderGlsl330.frag", "PresetWarpVertexShaderGlsl330.vert",
                    "TexturedDrawFragmentShaderGlsl330.frag", "TexturedDrawVertexShaderGlsl330.vert",
                    "UntexturedDrawFragmentShaderGlsl330.frag", "UntexturedDrawVertexShaderGlsl330.vert")
TRANSITION_SHADERS = ("TransitionShaderBuiltInCircleGlsl330.frag", "TransitionShaderBuiltInPlasmaGlsl330.frag",
                      "TransitionShaderBuiltInSimpleBlendGlsl330.frag", "TransitionShaderBuiltInSweepGlsl330.frag",
                      "TransitionShaderBuiltInWarpGlsl330.frag", "TransitionShaderBuiltInZoomBlurGlsl330.frag",
                      "TransitionVertexShaderGlsl330.vert", "TransitionShaderHeaderGlsl330.frag", "TransitionShaderMainGlsl330.frag")


def read(p: str) -> str:
    with open(p, encoding="utf-8", newline="") as f:
        return f.read()


def write(p: str, text: str):
    """only when it's different, so what was compiled from it before needn't be again"""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if os.path.exists(p) and read(p) == text:
        return
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def configure(template: str, values: dict) -> str:
    """CMake's configure_file(... @ONLY)"""
    return re.sub(r"@([A-Za-z_][A-Za-z0-9_]*)@", lambda m: values.get(m.group(1), ""), template)


def contents(folder: str, files) -> tuple[str, list]:
    text, names = "", []
    for f in files:
        name, kind = os.path.splitext(f)
        body = read(os.path.join(folder, f))
        if ')"' in body:
            raise SystemExit(f"{f} can't go into a raw string")
        text += f'static std::string k{name} = R"(\n{body})";\n\n'
        names.append((re.sub(r"Glsl([0-9]+)", "", name), kind))
    return text, names


def main(src: str, out: str):
    lib = os.path.join(src, "src", "libprojectM")
    mp = os.path.join(lib, "MilkdropPreset")
    text, names = contents(os.path.join(mp, "Shaders"), MILKDROP_SHADERS)
    values = {"STATIC_SHADER_CONTENTS": text,
              "STATIC_SHADER_ACCESSOR_DECLARATIONS": "".join(f"    std::string Get{n}();\n" for n, _ in names),
              "STATIC_SHADER_ACCESSOR_DEFINITIONS": "".join(
                  f"DECLARE_SHADER_ACCESSOR{'_NO_HEADER' if k == '.inc' else ''}({n});\n" for n, k in names)}
    for n in ("MilkdropStaticShaders.hpp", "MilkdropStaticShaders.cpp"):
        write(os.path.join(out, n), configure(read(os.path.join(mp, n + ".in")), values))
    r = os.path.join(lib, "Renderer")
    text, _ = contents(os.path.join(r, "TransitionShaders"), TRANSITION_SHADERS)
    write(os.path.join(out, "BuiltInTransitionsResources.hpp"),
          configure(read(os.path.join(r, "BuiltInTransitionsResources.hpp.in")), {"STATIC_SHADER_CONTENTS": text}))
    write(os.path.join(out, "projectM-4", "projectM_export.h"),
          "#pragma once\n#define PROJECTM_EXPORT __declspec(dllexport)\n#define PROJECTM_NO_EXPORT\n"
          "#define PROJECTM_DEPRECATED __attribute__((__deprecated__))\n"
          "#define PROJECTM_DEPRECATED_EXPORT PROJECTM_EXPORT PROJECTM_DEPRECATED\n"
          "#define PROJECTM_DEPRECATED_NO_EXPORT PROJECTM_NO_EXPORT PROJECTM_DEPRECATED\n")
    write(os.path.join(out, "projectM-4", "version.h"),
          "#pragma once\n#define PROJECTM_VERSION_MAJOR 4\n#define PROJECTM_VERSION_MINOR 1\n#define PROJECTM_VERSION_PATCH 8\n"
          '#define PROJECTM_VERSION_STRING "4.1.8"\n#define PROJECTM_VERSION_VCS "lyrelight"\n')
    write(os.path.join(out, "pm_config.h"),
          "#pragma once\n#define PROJECTM_FILESYSTEM_NAMESPACE std\n#define PROJECTM_FILESYSTEM_INCLUDE <filesystem>\n"
          '#define DATADIR_PATH ""\n#define PROJECTM_USE_THREADS 0\n')


if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]))
