import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import process from "node:process";
import { packageRoot } from "../shared/package.js";
import { getErrorCode, getErrorMessage } from "../shared/type-guards.js";
import { findBundledSevenZip } from "./manifests/seven-zip.js";

/** 7-Zip 可执行文件来源。 */
export interface SevenZipResult {
    /** 7z 可执行文件绝对路径。 */
    exe: string;
    /** 来源说明（内置资产 / 系统 / 环境变量）。 */
    source: string;
}

/** 7z 执行失败时的附加提示。 */
interface SevenZipFailureHint {
    /** 未找到可执行文件时的额外说明（安装指引）。 */
    hint?: string;
}

/** Find 7z.exe on the Windows PATH. */
/** Resolve the Windows 7-Zip executable, preferring a configured path. */
export function findSevenZip(): SevenZipResult {
    const envPath = process.env["NAPUKETTO_7Z_PATH"];
    if (envPath !== undefined && envPath !== "" && existsSync(envPath)) {
        return { exe: envPath, source: "环境变量 NAPUKETTO_7Z_PATH" };
    }
    const bundled = findBundledSevenZip(join(packageRoot(), "assets", "7zip"));
    if (bundled !== null) {
        return { exe: bundled, source: "内置资产 assets/7zip" };
    }
    return { exe: "7z.exe", source: "系统 PATH" };
}

/**
 * 运行 7z 子命令（失败抛带 stderr 与安装指引的错误）。
 */
export async function runSevenZip(
    sevenZip: string,
    args: readonly string[],
    options: SevenZipFailureHint = {},
): Promise<void> {
    await new Promise<void>((resolve, reject) => {
        execFile(sevenZip, args, { maxBuffer: 64 * 1024 * 1024 }, (err, _stdout, stderr) => {
            if (err === null) {
                resolve();
                return;
            }
            const code = getErrorCode(err);
            const installHint =
                code === "ENOENT"
                    ? `未找到 7z 可执行文件: ${sevenZip}\n` +
                      "（请安装 7-Zip 或用 NAPUKETTO_7Z_PATH 指定）"
                    : "";
            reject(
                new Error(
                    `7z 解包失败: ${args.join(" ")}\n${stderr.trim()}\n` +
                        `${installHint}${options.hint ?? ""}`,
                ),
            );
        });
    });
}
