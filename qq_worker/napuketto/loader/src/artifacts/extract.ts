/**
 * extract.ts：QQ 官方安装包解包与提取——NSIS 自解压格式，7za standalone 不支持 NSIS，必须完整版 7z（7z.exe + 7z.dll）。
 * NSIS 产物在 <extracted>/Files/，只取 resources/app 顶层 *.node + *.dll；214MB 真实 QQNT.dll 由 stub 替代，不需要。
 * 顶层全取可覆盖 wrapper.node 的直接/传递/delay-load 依赖，与 QQ 版本无关；wmpfsdk/avsdk 等大子目录跳过。
 */
import { existsSync } from "node:fs";
import { copyFile, mkdir, readdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { findSevenZip, runSevenZip } from "./seven-zip.js";
import type { QqInstallInfo } from "./types.js";

/** resources/app 下需要提取的文件扩展名（.node 原生模块 + .dll 依赖）。 */
const EXTRACT_EXTENSIONS = new Set([".node", ".dll"]);

/** 解包安装包到指定目录（spawn 7z x，失败抛错）。 */
export async function extractInstaller(
    installerPath: string,
    destDir: string,
    sevenZipPath?: string,
): Promise<void> {
    const sevenZip = sevenZipPath ?? findSevenZip().exe;
    await mkdir(destDir, { recursive: true });
    await runSevenZip(sevenZip, ["x", installerPath, `-o${destDir}`, "-y"], {
        hint: "（QQ 安装包是 NSIS 格式，需完整版 7z 而非 7za）",
    });
}

/**
 * 从解包目录提取运行所需文件到缓存：
 * resources/app 顶层全部 *.node + *.dll（保持同目录结构，PATH 前置即可解析依赖）。
 * 幂等：目标 wrapper.node 已存在则跳过。
 */
export async function extractWrapperFiles(
    extractedDir: string,
    version: string,
    cacheRoot: string,
): Promise<QqInstallInfo> {
    // NSIS 解包产物在 <extracted>/Files/（安装根），resources/app 在其下
    const appDir = join(extractedDir, "Files", "versions", version, "resources", "app");
    if (!existsSync(join(appDir, "wrapper.node"))) {
        throw new Error(`解包产物缺少 wrapper.node: ${appDir}`);
    }

    // 目标结构（与安装目录同构）：
    //   <cacheRoot>/<version>/versions/<version>/resources/app/*.{node,dll}
    const destAppDir = join(cacheRoot, version, "versions", version, "resources", "app");
    const destWrapper = join(destAppDir, "wrapper.node");

    // 幂等：已提取过则跳过
    if (existsSync(destWrapper)) {
        return buildCachedInfo(cacheRoot, version);
    }

    await mkdir(destAppDir, { recursive: true });
    const entries = await readdir(appDir, { withFileTypes: true });
    for (const entry of entries) {
        if (!entry.isFile()) {
            continue; // 跳过子目录（wmpfsdk/avsdk 等大目录不需要）
        }
        const dot = entry.name.lastIndexOf(".");
        const ext = dot >= 0 ? entry.name.slice(dot).toLowerCase() : "";
        if (!EXTRACT_EXTENSIONS.has(ext)) {
            continue; // 只提取 .node + .dll
        }
        await copyFile(join(appDir, entry.name), join(destAppDir, entry.name));
    }
    if (!existsSync(destWrapper)) {
        throw new Error(`提取失败：wrapper.node 未复制到 ${destWrapper}`);
    }

    return buildCachedInfo(cacheRoot, version);
}

function buildCachedInfo(cacheRoot: string, version: string): QqInstallInfo {
    const versionDir = join(cacheRoot, version);
    return {
        qqPath: join(versionDir, "QQ.exe"), // 语义占位（缓存目录无 QQ.exe）
        installDir: versionDir,
        version,
        wrapperPath: join(versionDir, "versions", version, "resources", "app", "wrapper.node"),
        source: "cached",
    };
}

/** 清理缓存版本目录（下载/解包失败残留，供调用方兜底）。 */
export async function clearCacheVersion(cacheRoot: string, version: string): Promise<void> {
    await rm(join(cacheRoot, version), { recursive: true, force: true });
}
