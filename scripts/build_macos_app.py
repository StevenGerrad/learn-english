"""macOS 薄原生宿主 ``Learn English.app`` 本地打包构建工具。

核心设计目标：
1. **独立权限身份**：生成拥有独立 ``CFBundleIdentifier`` (``com.learn-english.desktop``) 的原生 Mach-O
   ``.app``，在 macOS「系统与 App 保护覆盖 / 辅助功能」中直接对 ``Learn English.app`` 一次性授予全局权限，
   无需给 ``Terminal.app`` 开启高危全局特权；
2. **零冗余文件**：所有临时 C 源码与图标集均在系统临时目录中编译并自动销毁，不拷贝 ``.venv`` 或项目源码，
   生成的 ``Learn English.app`` 体积仅约 60KB；
3. **代码迭代免重新授权**：业务代码（``backend/``）、前端（``frontend/dist/``）、提示词（``prompts/``）
   与配置（``config.toml`` / ``.env``）保留在工作区原位由宿主动态加载。日常改代码或改提示词无需重编 ``.app``，
   签名哈希（``cdhash``）保持不变，macOS 系统权限永久有效；
4. **幂等签名保护**：默认检测到 ``Learn English.app`` 已存在且签名有效时直接跳过重编，防止误刷 ``cdhash``；
   仅在首次打包或显式传入 ``--rebuild`` 时原地覆盖更新。
"""

from __future__ import annotations

import argparse
import plistlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

#: 生成在项目根目录下的唯一应用包名称
APP_BUNDLE_NAME = "Learn English.app"
#: 应用唯一 Bundle Identifier（macOS TCC 权限绑定主键）
APP_BUNDLE_ID = "com.learn-english.desktop"
#: Mach-O 主可执行文件名
APP_EXECUTABLE_NAME = "LearnEnglish"

#: 薄原生 C 宿主源码：运行时解析 .venv/pyvenv.cfg 并通过 dlopen(RTLD_GLOBAL) 启动 backend.main
_LAUNCHER_C_SOURCE = r"""
#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void show_error_alert(const char *message) {
    const char *script =
        "on run argv\n"
        "  display alert \"Learn English 启动失败\" message (item 1 of argv) as critical\n"
        "end run";
    pid_t pid = fork();
    if (pid == 0) {
        execl("/usr/bin/osascript", "osascript", "-e", script, "--", message, (char *)NULL);
        _exit(1);
    }
}

static void trim_whitespace(char *s) {
    char *start = s;
    while (*start == ' ' || *start == '\t' || *start == '\r' || *start == '\n') {
        start++;
    }
    if (start != s) {
        memmove(s, start, strlen(start) + 1);
    }
    size_t len = strlen(s);
    while (len > 0 && (s[len - 1] == ' ' || s[len - 1] == '\t' || s[len - 1] == '\r' || s[len - 1] == '\n')) {
        s[--len] = '\0';
    }
}

static int resolve_project_root(const char *exe_real, char *out_root, char *out_bundle) {
    /* exe_real = <root>/Learn English.app/Contents/MacOS/LearnEnglish */
    char buf[PATH_MAX];
    strncpy(buf, exe_real, sizeof(buf) - 1);
    buf[sizeof(buf) - 1] = '\0';

    /* 向上剥离 /LearnEnglish -> /MacOS -> /Contents 得到 .app 路径 */
    for (int i = 0; i < 3; i++) {
        char *slash = strrchr(buf, '/');
        if (!slash) return -1;
        *slash = '\0';
    }
    strncpy(out_bundle, buf, PATH_MAX - 1);
    out_bundle[PATH_MAX - 1] = '\0';

    /* 再剥离 /Learn English.app 得到候选项目根目录 */
    char *slash = strrchr(buf, '/');
    if (slash) {
        *slash = '\0';
        char probe[PATH_MAX];
        snprintf(probe, sizeof(probe), "%s/.venv/pyvenv.cfg", buf);
        if (access(probe, R_OK) == 0) {
            strncpy(out_root, buf, PATH_MAX - 1);
            out_root[PATH_MAX - 1] = '\0';
            return 0;
        }
    }

#ifdef DEFAULT_PROJECT_ROOT
    char fallback_probe[PATH_MAX];
    snprintf(fallback_probe, sizeof(fallback_probe), "%s/.venv/pyvenv.cfg", DEFAULT_PROJECT_ROOT);
    if (access(fallback_probe, R_OK) == 0) {
        strncpy(out_root, DEFAULT_PROJECT_ROOT, PATH_MAX - 1);
        out_root[PATH_MAX - 1] = '\0';
        return 0;
    }
#endif
    return -1;
}

static int find_libpython_from_pyvenv(const char *project_root, char *out_dylib) {
    char cfg_path[PATH_MAX];
    snprintf(cfg_path, sizeof(cfg_path), "%s/.venv/pyvenv.cfg", project_root);
    FILE *fp = fopen(cfg_path, "r");
    if (!fp) return -1;

    char home_dir[PATH_MAX] = {0};
    char version_str[64] = {0};
    char line[PATH_MAX];
    while (fgets(line, sizeof(line), fp)) {
        char *eq = strchr(line, '=');
        if (!eq) continue;
        *eq = '\0';
        char *key = line;
        char *val = eq + 1;
        trim_whitespace(key);
        trim_whitespace(val);
        if (strcmp(key, "home") == 0) {
            strncpy(home_dir, val, sizeof(home_dir) - 1);
        } else if (strcmp(key, "version") == 0 || strcmp(key, "version_info") == 0) {
            if (version_str[0] == '\0') {
                strncpy(version_str, val, sizeof(version_str) - 1);
            }
        }
    }
    fclose(fp);

    if (!home_dir[0] || !version_str[0]) return -1;

    /* 提取 major.minor (如 "3.13") */
    int major = 3, minor = 13;
    if (sscanf(version_str, "%d.%d", &major, &minor) < 2) {
        return -1;
    }

    /* home_dir 通常形如 <base_prefix>/bin，取其父目录 <base_prefix> */
    char base_prefix[PATH_MAX];
    strncpy(base_prefix, home_dir, sizeof(base_prefix) - 1);
    base_prefix[sizeof(base_prefix) - 1] = '\0';
    char *last_slash = strrchr(base_prefix, '/');
    if (last_slash && strcmp(last_slash + 1, "bin") == 0) {
        *last_slash = '\0';
    }

    char candidates[4][PATH_MAX];
    snprintf(candidates[0], PATH_MAX, "%s/lib/libpython%d.%d.dylib", base_prefix, major, minor);
    snprintf(candidates[1], PATH_MAX, "%s/Python", base_prefix);
    snprintf(candidates[2], PATH_MAX, "%s/../lib/libpython%d.%d.dylib", home_dir, major, minor);
    snprintf(candidates[3], PATH_MAX, "%s/../Python", home_dir);

    for (int i = 0; i < 4; i++) {
        if (access(candidates[i], R_OK) == 0) {
            if (!realpath(candidates[i], out_dylib)) {
                strncpy(out_dylib, candidates[i], PATH_MAX - 1);
            }
            return 0;
        }
    }
    return -1;
}

int main(int argc, char *argv[]) {
    char exe_raw[PATH_MAX];
    uint32_t size = sizeof(exe_raw);
    if (_NSGetExecutablePath(exe_raw, &size) != 0) {
        show_error_alert("无法解析当前应用可执行文件路径。");
        return 1;
    }

    char exe_real[PATH_MAX];
    if (!realpath(exe_raw, exe_real)) {
        strncpy(exe_real, exe_raw, sizeof(exe_real) - 1);
        exe_real[sizeof(exe_real) - 1] = '\0';
    }

    char project_root[PATH_MAX] = {0};
    char bundle_path[PATH_MAX] = {0};
    if (resolve_project_root(exe_real, project_root, bundle_path) != 0) {
        show_error_alert("未找到项目虚拟环境 (.venv/pyvenv.cfg)，请先在项目根目录初始化 .venv。");
        return 1;
    }

    char dylib_path[PATH_MAX] = {0};
    if (find_libpython_from_pyvenv(project_root, dylib_path) != 0) {
        show_error_alert("无法从 .venv/pyvenv.cfg 解析对应的 libpython 动态库，请检查 Python 环境。");
        return 1;
    }

    char venv_dir[PATH_MAX];
    char venv_python[PATH_MAX];
    snprintf(venv_dir, sizeof(venv_dir), "%s/.venv", project_root);
    snprintf(venv_python, sizeof(venv_python), "%s/.venv/bin/python", project_root);

    if (chdir(project_root) != 0) {
        show_error_alert("无法切换工作目录至项目根目录。");
        return 1;
    }

    setenv("VIRTUAL_ENV", venv_dir, 1);
    setenv("PYTHONEXECUTABLE", venv_python, 1);
    setenv("PYTHONIOENCODING", "utf-8", 1);
    setenv("LEARN_ENGLISH_APP_BUNDLE", bundle_path, 1);

    void *handle = dlopen(dylib_path, RTLD_NOW | RTLD_GLOBAL);
    if (!handle) {
        char err_msg[1024];
        snprintf(err_msg, sizeof(err_msg), "加载 libpython 失败：%s", dlerror());
        show_error_alert(err_msg);
        return 1;
    }

    typedef int (*py_bytes_main_fn)(int, char **);
    py_bytes_main_fn py_main = (py_bytes_main_fn)dlsym(handle, "Py_BytesMain");
    if (!py_main) {
        show_error_alert("当前 Python 动态库不支持 Py_BytesMain 接口（需 Python 3.8+）。");
        return 1;
    }

    /* 组装传给 Python 的参数：python -m backend.main --app-id learn-english [额外参数] */
    char **py_argv = calloc((size_t)argc + 8, sizeof(char *));
    if (!py_argv) return 1;

    int n = 0;
    py_argv[n++] = venv_python;
    py_argv[n++] = "-m";
    py_argv[n++] = "backend.main";

    int has_app_id = 0;
    for (int i = 1; i < argc; i++) {
        if (strncmp(argv[i], "-psn_", 5) == 0) {
            continue;
        }
        if (strncmp(argv[i], "--app-id", 8) == 0) {
            has_app_id = 1;
        }
        py_argv[n++] = argv[i];
    }
    if (!has_app_id) {
        py_argv[n++] = "--app-id";
        py_argv[n++] = "learn-english";
    }
    py_argv[n] = NULL;

    return py_main(n, py_argv);
}
"""


def _is_valid_existing_bundle(app_dir: Path) -> bool:
    """检查已有 ``Learn English.app`` 是否完整且通过 macOS ``codesign`` 签名校验。

    :param app_dir: ``Learn English.app`` 目录路径。
    :returns: 已存在且签名完好返回 ``True``，否则返回 ``False``。
    """
    exe_path = app_dir / "Contents" / "MacOS" / APP_EXECUTABLE_NAME
    plist_path = app_dir / "Contents" / "Info.plist"
    if not exe_path.is_file() or not plist_path.is_file():
        return False

    res = subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0


def _generate_app_icns(output_icns: Path, temp_dir: Path) -> bool:
    """使用 PyObjC ``AppKit`` 矢量绘制应用图标并通过 ``iconutil`` 生成 ``AppIcon.icns``。

    :param output_icns: 目标 ``.icns`` 输出路径。
    :param temp_dir: 临时构建目录（构建结束自动销毁）。
    :returns: 成功生成图标返回 ``True``；环境不支持时返回 ``False``。
    """
    try:
        import AppKit
        from Foundation import NSMakePoint, NSMakeRect, NSMakeSize
    except ImportError:
        return False

    iconset_dir = temp_dir / "AppIcon.iconset"
    iconset_dir.mkdir(parents=True, exist_ok=True)

    def _render_png(pixel_size: int, target_png: Path) -> None:
        rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None,
            pixel_size,
            pixel_size,
            8,
            4,
            True,
            False,
            AppKit.NSCalibratedRGBColorSpace,
            0,
            0,
        )
        rep.setSize_(NSMakeSize(float(pixel_size), float(pixel_size)))
        ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        AppKit.NSGraphicsContext.saveGraphicsState()
        AppKit.NSGraphicsContext.setCurrentContext_(ctx)
        try:
            s = float(pixel_size)
            pad = s * 0.08
            radius = s * 0.22
            bg_rect = NSMakeRect(pad, pad, s - pad * 2, s - pad * 2)
            bg_path = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                bg_rect,
                radius,
                radius,
            )

            c_top = AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.38, 0.35, 0.96, 1.0)
            c_bot = AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.24, 0.20, 0.78, 1.0)
            grad = AppKit.NSGradient.alloc().initWithStartingColor_endingColor_(c_bot, c_top)
            grad.drawInBezierPath_angle_(bg_path, 90.0)

            # 绘制三道代表 English-First 阅读学习卡片的圆角横条与右上角亮点
            bar_specs = (
                (0.62, 0.52, 1.0),
                (0.46, 0.38, 0.88),
                (0.30, 0.50, 0.76),
            )
            bar_h = s * 0.082
            left_x = s * 0.24
            for y_ratio, w_ratio, alpha in bar_specs:
                AppKit.NSColor.colorWithCalibratedWhite_alpha_(1.0, alpha).setFill()
                bar = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(left_x, s * y_ratio, s * w_ratio, bar_h),
                    bar_h * 0.48,
                    bar_h * 0.48,
                )
                bar.fill()

            # 右上角翠绿状态圆点
            dot_r = s * 0.055
            AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.20, 0.88, 0.62, 1.0).setFill()
            dot = AppKit.NSBezierPath.bezierPathWithOvalInRect_(
                NSMakeRect(s * 0.71, s * 0.68, dot_r * 2, dot_r * 2)
            )
            dot.fill()
            _ = NSMakePoint(0.0, 0.0)
        finally:
            AppKit.NSGraphicsContext.restoreGraphicsState()

        png_data = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
        if png_data is not None:
            Path(target_png).write_bytes(bytes(png_data))

    size_entries = (
        (16, "icon_16x16.png"),
        (32, "icon_16x16@2x.png"),
        (32, "icon_32x32.png"),
        (64, "icon_32x32@2x.png"),
        (128, "icon_128x128.png"),
        (256, "icon_128x128@2x.png"),
        (256, "icon_256x256.png"),
        (512, "icon_256x256@2x.png"),
        (512, "icon_512x512.png"),
        (1024, "icon_512x512@2x.png"),
    )
    for px, filename in size_entries:
        _render_png(px, iconset_dir / filename)

    res = subprocess.run(
        ["/usr/bin/iconutil", "-c", "icns", str(iconset_dir), "-o", str(output_icns)],
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0 and output_icns.is_file()


def build_macos_app(project_root: Path, *, rebuild: bool = False) -> Path:
    """在项目根目录构建并本地签名 ``Learn English.app`` 薄原生宿主包。

    :param project_root: 项目根目录绝对路径。
    :param rebuild: 为 ``False`` 时若包已存在且签名完好则直接复用（保护已授予的系统权限）；
                    为 ``True`` 时强制原地重新编译并重签。
    :returns: 生成完毕的 ``Learn English.app`` 路径。
    :raises RuntimeError: 当缺少 ``clang`` / ``codesign`` 或编译签名失败时抛出。
    """
    resolved_root = project_root.resolve()
    app_dir = resolved_root / APP_BUNDLE_NAME

    if not rebuild and _is_valid_existing_bundle(app_dir):
        print(f"[skip] 已存在签名完好的 {APP_BUNDLE_NAME}，直接复用以保持 macOS 权限稳定: {app_dir}")
        return app_dir

    contents_dir = app_dir / "Contents"
    macos_dir = contents_dir / "MacOS"
    resources_dir = contents_dir / "Resources"

    with tempfile.TemporaryDirectory(prefix="learn-english-build-") as tmp_str:
        tmp_dir = Path(tmp_str)
        c_file = tmp_dir / "launcher.c"
        compiled_bin = tmp_dir / APP_EXECUTABLE_NAME
        c_file.write_text(_LAUNCHER_C_SOURCE, encoding="utf-8")

        compile_cmd = [
            "/usr/bin/clang",
            "-O2",
            "-Wall",
            "-Wextra",
            f'-DDEFAULT_PROJECT_ROOT="{resolved_root}"',
            str(c_file),
            "-o",
            str(compiled_bin),
        ]
        comp = subprocess.run(compile_cmd, capture_output=True, text=True, check=False)
        if comp.returncode != 0:
            raise RuntimeError(f"编译 macOS 原生启动器失败:\n{comp.stderr}")

        # 原地清理旧目录并写入最小化三文件结构（Info.plist + Mach-O + AppIcon.icns）
        if app_dir.exists():
            shutil.rmtree(app_dir)
        macos_dir.mkdir(parents=True, exist_ok=True)
        resources_dir.mkdir(parents=True, exist_ok=True)

        target_bin = macos_dir / APP_EXECUTABLE_NAME
        shutil.copy2(compiled_bin, target_bin)
        target_bin.chmod(0o755)

        icns_path = resources_dir / "AppIcon.icns"
        has_icon = _generate_app_icns(icns_path, tmp_dir)

        info_plist = {
            "CFBundleDevelopmentRegion": "zh_CN",
            "CFBundleDisplayName": "Learn English",
            "CFBundleName": "Learn English",
            "CFBundleExecutable": APP_EXECUTABLE_NAME,
            "CFBundleIdentifier": APP_BUNDLE_ID,
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": "0.1.0",
            "CFBundleVersion": "1",
            "LSMinimumSystemVersion": "13.0",
            "LSUIElement": True,
            "NSHighResolutionCapable": True,
        }
        if has_icon:
            info_plist["CFBundleIconFile"] = "AppIcon"

        with (contents_dir / "Info.plist").open("wb") as fh:
            plistlib.dump(info_plist, fh)

        # 清理可能附带的 Finder 扩展属性后执行固定标识符本地签名
        subprocess.run(["/usr/bin/xattr", "-cr", str(app_dir)], check=False)
        sign = subprocess.run(
            [
                "/usr/bin/codesign",
                "--force",
                "--deep",
                "--sign",
                "-",
                "--identifier",
                APP_BUNDLE_ID,
                str(app_dir),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if sign.returncode != 0:
            raise RuntimeError(f"签名 {APP_BUNDLE_NAME} 失败:\n{sign.stderr}")

    print(f"[ok] 已成功构建并签名薄原生宿主应用: {app_dir}")
    return app_dir


def main() -> None:
    """命令行入口：构建或按需原地重建 ``Learn English.app``。"""
    if sys.platform != "darwin":
        raise SystemExit("scripts/build_macos_app.py 仅支持在 macOS 上运行。")

    parser = argparse.ArgumentParser(description="构建 macOS 薄原生宿主 Learn English.app")
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="强制原地重新编译并重签 Learn English.app（注意：重签后需在系统设置重新确认一次权限）。",
    )
    args = parser.parse_args()
    project_root = Path(__file__).resolve().parent.parent
    build_macos_app(project_root, rebuild=args.rebuild)


if __name__ == "__main__":
    main()
